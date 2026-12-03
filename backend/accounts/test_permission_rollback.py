"""Independent rollback restores evidence only; no direct or stale permission edits."""
import uuid
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.conf import settings
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .action_quotas import redis_client
from .incident_investigation import access_snapshot
from .mfa_service import cipher
from .test_platform_totp_fixtures import consumed_platform_otp
from .models import (AuthSession, MfaLoginChallenge, Organization, PrivilegedAccountIncident,
                     RefreshToken, StaffAccessChange, StaffAccessRollback, TotpDevice, User)


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False,
                   PLATFORM_LOGIN_LIMIT_ENABLED=True,
                   PLATFORM_LOGIN_ACCOUNT_LIMIT=8, PLATFORM_LOGIN_PEER_LIMIT=30,
                   CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class PermissionRollbackTests(TestCase):
    password = 'Rollback-test-password!2408'

    def setUp(self):
        # The pre-auth login limiter uses Redis directly, not Django's cache.
        # PostgreSQL test rollback and cache.clear() cannot reset its budgets.
        self.login_prefix = f'techgear:permission-rollback-test:{uuid.uuid4().hex}'
        config = override_settings(ACTION_QUOTA_KEY_PREFIX=self.login_prefix)
        config.enable()
        self.addCleanup(config.disable)
        self.login_redis = redis_client(settings.ACTION_QUOTA_REDIS_URL)
        self.login_redis.ping()
        self.addCleanup(self.remove_login_test_keys)
        cache.clear()
        self.clock = timezone.now()
        clock = patch('django.utils.timezone.now',side_effect=lambda:self.clock)
        clock.start(); self.addCleanup(clock.stop)
        self.org = Organization.objects.create(name='Rollback tenant')
        self.admin = User.objects.create_user('admin@example.com',role=User.Role.ADMIN,organization=self.org)
        self.staff = User.objects.create_user('staff@example.com',role=User.Role.OPERATIONS,organization=self.org,
                 crm_permissions=['products'],approval_authorities={'products':'MAKER'},action_quota_limit=10)
        self.platform = User.objects.create_user('platform@example.com',self.password,role=User.Role.PLATFORM_ADMIN,is_staff=True)
        self.officer = User.objects.create_user('officer@example.com',self.password,role=User.Role.PLATFORM_SECURITY_OFFICER,is_staff=True)
        self.before = access_snapshot(self.staff)
        self.staff.crm_permissions=['products','categories']; self.staff.approval_authorities={'products':'APPROVER'}
        self.staff.action_quota_limit=25; self.staff.save()
        self.after = access_snapshot(self.staff)
        self.change = StaffAccessChange.objects.create(organization=self.org,actor=self.admin,target=self.staff,before=self.before,after=self.after)
        self.clock += timedelta(seconds=31)
        self.admin.security_locked_at=self.clock; self.admin.save(update_fields=['security_locked_at'])
        self.incident = PrivilegedAccountIncident.objects.create(user=self.admin,organization=self.org,locked_by=self.platform,
                reason='Test compromise',status='REVIEW_CONFIRMED',reviewed_by=self.officer,reviewed_at=self.clock)
        self.seeds={}
        self.maker=self.login(self.platform,'platform_admin')
        self.checker=self.login(self.officer,'platform_security')
        self.maker_url=reverse('platform_admin:permission_rollback')
        self.checker_url=reverse('platform_security:permission_rollback')

    def remove_login_test_keys(self):
        # Delete only keys in this test's unique namespace, never the live
        # sign-in counters or other tests' Redis data.
        keys = list(self.login_redis.scan_iter(match=f'{self.login_prefix}:*'))
        if keys:
            self.login_redis.delete(*keys)

    def code(self,user):
        return pyotp.TOTP(self.seeds[user.pk]).generate_otp(int(self.clock.timestamp())//30)

    def login(self,user,namespace):
        seed=pyotp.random_base32(); self.seeds[user.pk]=seed
        TotpDevice.objects.create(user=user,confirmed_at=self.clock,encrypted_secret=cipher().encrypt(seed.encode()).decode())
        client=Client()
        self.assertEqual(client.post(reverse(namespace+':login'),{'username':user.email,'password':self.password,'otp':self.code(user)}).status_code,302)
        return client

    def request(self,**kwargs):
        self.clock+=timedelta(seconds=31)
        return self.maker.post(self.maker_url,{'target':self.change.pk,'incident':self.incident.pk,'action':'REQUEST',
                'note':'Unauthorized access independently investigated','otp':self.code(self.platform),**kwargs})

    def decision(self,action='APPROVE',**kwargs):
        self.clock+=timedelta(seconds=31)
        return self.checker.post(self.checker_url,{'target':StaffAccessRollback.objects.latest('pk').pk,'incident':self.incident.pk,
                'action':action,'note':'Reviewed the remediation','otp':self.code(self.officer),**kwargs})

    def test_independent_restore_and_session_revocation(self):
        session=AuthSession.objects.create(user=self.staff,expires_at=self.clock+timedelta(hours=1),mfa_verified_at=self.clock)
        token=RefreshToken.objects.create(user=self.staff,session=session,jti=uuid.uuid4(),expires_at=session.expires_at)
        MfaLoginChallenge.objects.create(user=self.staff,token_digest='a'*64,password_digest='b'*64,expires_at=session.expires_at)
        self.assertEqual(self.request().status_code,302)
        self.staff.refresh_from_db(); self.assertEqual(access_snapshot(self.staff),self.after)
        self.assertEqual(self.decision().status_code,302)
        self.staff.refresh_from_db(); session.refresh_from_db(); token.refresh_from_db(); self.admin.refresh_from_db()
        item=StaffAccessRollback.objects.get()
        self.assertEqual(item.status,'APPROVED'); self.assertEqual(access_snapshot(self.staff),self.before)
        self.assertEqual(item.applied_change.before,self.after); self.assertEqual(item.applied_change.after,self.before)
        self.assertEqual(item.decided_by_id,self.officer.pk)
        self.assertIsNotNone(session.revoked_at); self.assertIsNotNone(token.revoked_at)
        self.assertFalse(MfaLoginChallenge.objects.filter(user=self.staff).exists())
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertEqual(self.decision().status_code,409)
        self.assertEqual(self.request().status_code,409)

    def test_rejection_and_role_separation(self):
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.request(action='APPROVE').status_code,403)
        self.assertEqual(self.decision(action='REQUEST').status_code,403)
        self.assertEqual(self.decision('REJECT').status_code,302)
        self.staff.refresh_from_db(); self.assertEqual(access_snapshot(self.staff),self.after)
        self.assertEqual(StaffAccessRollback.objects.get().status,'REJECTED')
        self.assertEqual(StaffAccessChange.objects.count(),1)

    def test_stale_or_newer_edit_blocks_approval(self):
        self.assertEqual(self.request().status_code,302)
        self.staff.action_quota_limit=15; self.staff.save(update_fields=['action_quota_limit'])
        self.assertEqual(self.decision().status_code,409)
        # Even if current values return to the recorded after-state, a newer tracked edit blocks restoration.
        self.staff.action_quota_limit=25; self.staff.save(update_fields=['action_quota_limit'])
        StaffAccessChange.objects.create(organization=self.org,actor=self.platform,target=self.staff,before=self.before,after=self.after)
        self.assertEqual(self.decision().status_code,409)
        self.staff.refresh_from_db(); self.assertEqual(access_snapshot(self.staff),self.after)

    def test_scope_and_privileged_targets_blocked(self):
        other=Organization.objects.create(name='Other tenant')
        self.staff.organization=other; self.staff.save(update_fields=['organization'])
        self.assertEqual(self.request().status_code,409)
        self.staff.organization=self.org; self.staff.security_recovery_approver=True
        self.staff.save(update_fields=['organization','security_recovery_approver'])
        self.assertEqual(self.request().status_code,409)
        self.assertFalse(StaffAccessRollback.objects.exists())

    def test_fresh_mfa_and_active_containment_required(self):
        anonymous=Client(); self.assertEqual(anonymous.get(self.maker_url).status_code,302)
        self.assertEqual(self.maker.get(self.checker_url).status_code,302)
        replay = consumed_platform_otp(self, self.platform)
        last = TotpDevice.objects.get(user=self.platform).last_counter
        self.assertEqual(self.request(otp=replay).status_code,403)
        self.assertFalse(StaffAccessRollback.objects.exists())
        self.assertEqual(TotpDevice.objects.get(user=self.platform).last_counter, last)
        self.assertEqual(self.request().status_code,302)
        self.incident.status='RESOLVED'; self.incident.resolved_at=self.clock; self.incident.save()
        self.assertEqual(self.decision().status_code,409)

    def test_revoked_initiator_blocks_approval(self):
        self.assertEqual(self.request().status_code,302)
        self.platform.is_active=False; self.platform.save(update_fields=['is_active'])
        self.assertEqual(self.decision().status_code,409)
        self.staff.refresh_from_db(); self.assertEqual(access_snapshot(self.staff),self.after)

    def test_evidence_failure_reverts_entire_restore(self):
        self.assertEqual(self.request().status_code,302)
        with patch('accounts.models.StaffAccessChange.objects.create',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):
                self.decision()
        self.staff.refresh_from_db(); self.assertEqual(access_snapshot(self.staff),self.after)
        self.assertEqual(StaffAccessRollback.objects.get().status,'PENDING_APPROVAL')

    def test_expired_and_duplicate_requests(self):
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.request().status_code,409)
        item=StaffAccessRollback.objects.get()
        StaffAccessRollback.objects.filter(pk=item.pk).update(requested_at=self.clock-timedelta(hours=25))
        self.assertEqual(self.decision().status_code,409)
        self.assertEqual(self.request().status_code,302)
        item.refresh_from_db(); self.assertEqual(item.status,'EXPIRED')
        self.assertEqual(StaffAccessRollback.objects.filter(status='PENDING_APPROVAL').count(),1)
