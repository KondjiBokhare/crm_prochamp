"""Temporary authority never changes the delegate's permanent role or ordinary permissions."""
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from . import test_staff_remediation as fixtures
from .mfa_service import cipher
from .models import AccountSecurityLock, AuthSession, Organization, TemporaryAdminGrant, TotpDevice, User


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True,
                   CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class TemporaryAdminTests(TestCase):
    password = fixtures.StaffRemediationTests.password
    code = fixtures.StaffRemediationTests.code
    login = fixtures.StaffRemediationTests.login

    def setUp(self):
        fixtures.StaffRemediationTests.setUp(self)
        self.delegate = User.objects.create_user('delegate@example.com',self.password,role=User.Role.MANAGEMENT,organization=self.org)
        self.seeds[self.delegate.pk] = pyotp.random_base32()
        TotpDevice.objects.create(user=self.delegate,confirmed_at=self.clock,encrypted_secret=cipher().encrypt(self.seeds[self.delegate.pk].encode()).decode())
        self.maker_url = reverse('platform_admin:temporary_admin')
        self.checker_url = reverse('platform_security:temporary_admin')
        self.api_url = '/api/auth/temporary-admin/'
        self.client_api = APIClient()

    def request(self, **kwargs):
        self.clock += timedelta(seconds=31)
        return self.maker.post(self.maker_url,{'target':self.delegate.pk,'incident':self.incident.pk,'action':'REQUEST','note':'Verified dedicated emergency delegate','otp':self.code(self.platform),**kwargs})

    def decision(self, action='APPROVE', **kwargs):
        self.clock += timedelta(seconds=31)
        return self.checker.post(self.checker_url,{'target':TemporaryAdminGrant.objects.latest('pk').pk,'action':action,'note':'Independent decision','otp':self.code(self.officer),**kwargs})

    def auth(self, user=None, session=None):
        user = user or self.delegate
        session = session or AuthSession.objects.create(user=user,expires_at=self.clock+timedelta(days=1),mfa_verified_at=self.clock)
        self.client_api.force_authenticate(user=user,token={'sid':str(session.pk)})
        return session

    def activate(self):
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.decision().status_code,302)
        self.auth()

    def lock(self, target=None, **changes):
        self.clock += timedelta(seconds=31)
        return self.client_api.post(self.api_url,{'target':(target or self.staff).pk,'note':'Confirmed suspicious staff activity',**changes},format='json',HTTP_X_ACTION_OTP=self.code(self.delegate))

    def test_separation_and_fresh_session(self):
        old=self.auth()
        self.assertEqual(self.client_api.get(self.api_url).status_code,403)
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.client_api.get(self.api_url).status_code,403)
        self.assertEqual(self.maker.post(self.maker_url,{'target':TemporaryAdminGrant.objects.get().pk,'action':'APPROVE','note':'Wrong role','otp':self.code(self.platform)}).status_code,403)
        self.assertEqual(self.decision().status_code,302)
        old.refresh_from_db(); self.assertIsNotNone(old.revoked_at)
        self.assertEqual(self.client_api.get(self.api_url).status_code,403)
        self.auth()
        result=self.client_api.get(self.api_url)
        self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(self.client_api.get('/api/auth/me/').data['temporary_admin_expires_at'],TemporaryAdminGrant.objects.get().expires_at.isoformat())
        self.delegate.refresh_from_db()
        self.assertEqual(self.delegate.role,User.Role.MANAGEMENT)
        self.assertEqual(self.delegate.crm_permissions,[])
        self.assertEqual(self.client_api.get('/api/auth/staff/').status_code,403)
        self.assertEqual(self.client_api.get('/api/auth/recovery-requests/').status_code,403)

    def test_lock_scoped_and_revokes_target_sessions(self):
        self.activate()
        session=AuthSession.objects.create(user=self.staff,expires_at=self.clock+timedelta(hours=1),mfa_verified_at=self.clock)
        outsider=User.objects.create_user('other@example.com',role=User.Role.OPERATIONS,organization=Organization.objects.create(name='Other tenant'))
        officer=User.objects.create_user('tenant-security@example.com',role=User.Role.MANAGEMENT,organization=self.org,security_recovery_approver=True)
        for target in (outsider,officer,self.admin,self.delegate):
            self.assertEqual(self.lock(target).status_code,404)
        self.assertEqual(self.client_api.post(self.api_url,{'target':self.staff.pk,'note':'Missing proof'},format='json').status_code,403)
        self.assertEqual(self.lock(action='UNLOCK').status_code,400)
        self.assertEqual(self.lock().status_code,201)
        self.staff.refresh_from_db(); session.refresh_from_db()
        self.assertIsNotNone(self.staff.security_locked_at); self.assertIsNotNone(session.revoked_at)
        lock=AccountSecurityLock.objects.get(user=self.staff)
        self.assertEqual(lock.history[0]['grant_id'],TemporaryAdminGrant.objects.get().pk)
        self.assertEqual(self.lock().status_code,409)
        self.assertEqual(self.client_api.post(f'/api/auth/security-locks/{self.staff.pk}/decision/',{'decision':'REQUEST_UNLOCK','note':'Not allowed'},format='json').status_code,403)

    def test_expiry_disables_old_authority(self):
        self.activate()
        TemporaryAdminGrant.objects.update(expires_at=self.clock-timedelta(seconds=1))
        self.assertEqual(self.client_api.get(self.api_url).status_code,403)
        self.assertEqual(self.lock().status_code,403)
        self.assertIsNone(self.client_api.get('/api/auth/me/').data['temporary_admin_expires_at'])
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(TemporaryAdminGrant.objects.filter(status='EXPIRED').count(),1)

    def test_resolution_disables_authority(self):
        self.activate()
        self.incident.status='RESOLVED'; self.incident.resolved_at=self.clock; self.incident.save()
        self.assertEqual(self.client_api.get(self.api_url).status_code,403)
        self.assertEqual(self.lock().status_code,403)

    def test_independent_rejection_and_revocation(self):
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.decision('REJECT').status_code,302)
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.decision().status_code,302)
        session=self.auth()
        self.assertEqual(self.decision('REVOKE').status_code,302)
        session.refresh_from_db(); self.assertIsNotNone(session.revoked_at)
        self.assertEqual(self.client_api.get(self.api_url).status_code,403)

    def test_ineligible_candidate_duplicate_and_changed_authority(self):
        self.assertEqual(self.request(target=self.staff.pk).status_code,409)
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.request().status_code,409)
        self.delegate.crm_permissions=['products']; self.delegate.save(update_fields=['crm_permissions'])
        self.assertEqual(self.decision().status_code,409)
        self.delegate.crm_permissions=[]; self.delegate.save(update_fields=['crm_permissions'])
        self.platform.is_active=False; self.platform.save(update_fields=['is_active'])
        self.assertEqual(self.decision().status_code,409)

    def test_audit_failure_reverts_lock(self):
        self.activate()
        with patch('accounts.temporary_admin.AccountSecurityLock.objects.create',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):
                self.lock()
        self.staff.refresh_from_db(); self.assertIsNone(self.staff.security_locked_at)

    def test_changed_delegate_or_platform_authority_blocks_active_grant(self):
        self.activate()
        self.delegate.security_recovery_approver=True; self.delegate.save(update_fields=['security_recovery_approver'])
        self.assertEqual(self.client_api.get(self.api_url).status_code,403)
        self.delegate.security_recovery_approver=False; self.delegate.save(update_fields=['security_recovery_approver'])
        self.officer.is_active=False; self.officer.save(update_fields=['is_active'])
        self.assertEqual(self.client_api.get(self.api_url).status_code,403)
