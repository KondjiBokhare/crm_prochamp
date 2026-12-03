"""Independent suspension preserves accepted invitation evidence and blocks account access."""
import uuid
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .mfa_service import cipher
from .test_platform_totp_fixtures import consumed_platform_otp
from .test_quota_fixtures import isolate_platform_login_budget
from .models import (AuthSession, MfaLoginChallenge, Organization, PrivilegedAccountIncident,
                     RefreshToken, StaffInvitation, StaffAccountRemediation, TotpDevice, User)


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False,
                   CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class StaffRemediationTests(TestCase):
    password = 'Rollback-test-password!2408'

    def setUp(self):
        isolate_platform_login_budget(self)
        cache.clear()
        self.clock = timezone.now()
        clock = patch('django.utils.timezone.now',side_effect=lambda:self.clock)
        clock.start(); self.addCleanup(clock.stop)
        self.org = Organization.objects.create(name='Rollback tenant')
        self.admin = User.objects.create_user('admin@example.com',role=User.Role.ADMIN,organization=self.org)
        self.staff = User.objects.create_user('staff@example.com',self.password,role=User.Role.OPERATIONS,organization=self.org,
                 crm_permissions=['products'],approval_authorities={'products':'MAKER'},action_quota_limit=10)
        self.platform = User.objects.create_user('platform@example.com',self.password,role=User.Role.PLATFORM_ADMIN,is_staff=True)
        self.officer = User.objects.create_user('officer@example.com',self.password,role=User.Role.PLATFORM_SECURITY_OFFICER,is_staff=True)
        self.invite = StaffInvitation.objects.create(organization=self.org, email=self.staff.email,
                name='Test employee', role=self.staff.role, permissions=['products'], created_by=self.admin,
                token_digest='c'*64, expires_at=self.clock+timedelta(hours=24),
                accepted_at=self.clock, accepted_user=self.staff)
        self.clock += timedelta(seconds=31)
        self.admin.security_locked_at=self.clock; self.admin.save(update_fields=['security_locked_at'])
        self.incident = PrivilegedAccountIncident.objects.create(user=self.admin,organization=self.org,locked_by=self.platform,
                reason='Test compromise',status='REVIEW_CONFIRMED',reviewed_by=self.officer,reviewed_at=self.clock)
        self.seeds={}
        self.maker=self.login(self.platform,'platform_admin')
        self.checker=self.login(self.officer,'platform_security')
        self.maker_url=reverse('platform_admin:staff_remediation')
        self.checker_url=reverse('platform_security:staff_remediation')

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
        return self.maker.post(self.maker_url,{'target':self.invite.pk,'incident':self.incident.pk,'action':'REQUEST',
                'note':'Unauthorized access independently investigated','otp':self.code(self.platform),**kwargs})

    def decision(self,action='APPROVE',**kwargs):
        self.clock+=timedelta(seconds=31)
        return self.checker.post(self.checker_url,{'target':StaffAccountRemediation.objects.latest('pk').pk,'incident':self.incident.pk,
                'action':action,'note':'Reviewed the remediation','otp':self.code(self.officer),**kwargs})

    def test_independent_suspension_and_session_revocation(self):
        from .token_service import create_access_token
        from rest_framework.test import APIClient
        session=AuthSession.objects.create(user=self.staff,expires_at=self.clock+timedelta(hours=1),mfa_verified_at=self.clock)
        token=RefreshToken.objects.create(user=self.staff,session=session,jti=uuid.uuid4(),expires_at=session.expires_at)
        MfaLoginChallenge.objects.create(user=self.staff,token_digest='a'*64,password_digest='b'*64,expires_at=session.expires_at)
        # Issue at real time so this assertion is not affected by the simulated TOTP clock.
        with patch('django.utils.timezone.now', return_value=self.clock-timedelta(seconds=31)):
            access=create_access_token(self.staff,session)
        api=APIClient(); api.credentials(HTTP_AUTHORIZATION='Bearer '+access)
        self.assertEqual(api.get('/api/auth/me/').status_code,200)
        self.assertEqual(self.request().status_code,302)
        self.staff.refresh_from_db(); self.assertTrue(self.staff.is_active)
        self.assertEqual(self.decision().status_code,302)
        self.staff.refresh_from_db(); session.refresh_from_db(); token.refresh_from_db(); self.invite.refresh_from_db()
        self.assertFalse(self.staff.is_active)
        self.assertIsNotNone(session.revoked_at); self.assertIsNotNone(token.revoked_at)
        self.assertFalse(MfaLoginChallenge.objects.filter(user=self.staff).exists())
        self.assertEqual(self.invite.accepted_user_id,self.staff.pk)
        self.assertEqual(StaffAccountRemediation.objects.get().status,'APPROVED')
        self.assertEqual(api.get('/api/auth/me/').status_code,401)
        api.credentials()
        self.assertEqual(api.post('/api/auth/login/',{'email':self.staff.email,'password':self.password},format='json').status_code,403)
        self.assertEqual(self.decision().status_code,409)

    def test_rejection_and_role_separation(self):
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.request(action='APPROVE').status_code,403)
        self.assertEqual(self.decision(action='REQUEST').status_code,403)
        self.assertEqual(self.decision('REJECT').status_code,302)
        self.staff.refresh_from_db(); self.assertTrue(self.staff.is_active)
        self.assertEqual(StaffAccountRemediation.objects.get().status,'REJECTED')

    def test_scope_and_privileged_targets_blocked(self):
        other=Organization.objects.create(name='Other tenant')
        self.staff.organization=other; self.staff.save(update_fields=['organization'])
        self.assertEqual(self.request().status_code,409)
        self.staff.organization=self.org; self.staff.security_recovery_approver=True
        self.staff.save(update_fields=['organization','security_recovery_approver'])
        self.assertEqual(self.request().status_code,409)
        self.assertFalse(StaffAccountRemediation.objects.exists())

    def test_unaccepted_and_wrong_actor_evidence_blocked(self):
        self.invite.accepted_at=None; self.invite.save(update_fields=['accepted_at'])
        self.assertEqual(self.request().status_code,404)
        self.invite.accepted_at=self.incident.locked_at
        self.invite.created_by=self.platform; self.invite.save(update_fields=['accepted_at','created_by'])
        self.assertEqual(self.request().status_code,404)

    def test_changed_target_and_revoked_initiator_block_approval(self):
        self.assertEqual(self.request().status_code,302)
        self.staff.email='changed@example.com'; self.staff.save(update_fields=['email'])
        self.assertEqual(self.decision().status_code,409)
        self.staff.email=self.invite.email; self.staff.save(update_fields=['email'])
        self.platform.is_active=False; self.platform.save(update_fields=['is_active'])
        self.assertEqual(self.decision().status_code,409)
        self.staff.refresh_from_db(); self.assertTrue(self.staff.is_active)

    def test_mfa_and_active_containment(self):
        replay = consumed_platform_otp(self, self.platform)
        last = TotpDevice.objects.get(user=self.platform).last_counter
        self.assertEqual(self.request(otp=replay).status_code,403)
        self.assertFalse(StaffAccountRemediation.objects.exists())
        self.assertEqual(TotpDevice.objects.get(user=self.platform).last_counter, last)
        self.assertEqual(self.request().status_code,302)
        self.incident.status='RESOLVED'; self.incident.resolved_at=self.clock; self.incident.save()
        self.assertEqual(self.decision().status_code,409)

    def test_expired_and_duplicate_requests(self):
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.request().status_code,409)
        item=StaffAccountRemediation.objects.get()
        StaffAccountRemediation.objects.filter(pk=item.pk).update(requested_at=self.clock-timedelta(hours=25))
        self.assertEqual(self.decision().status_code,409)
        self.assertEqual(self.request().status_code,302)
        item.refresh_from_db(); self.assertEqual(item.status,'EXPIRED')

    def test_audit_failure_reverts_suspension(self):
        self.assertEqual(self.request().status_code,302)
        with patch('accounts.models.StaffAccountRemediation.save',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):
                self.decision()
        self.staff.refresh_from_db(); self.assertTrue(self.staff.is_active)
        self.assertEqual(StaffAccountRemediation.objects.get().status,'PENDING_APPROVAL')
