"""Restoration requires a completed replacement and a separate current decision."""
from datetime import datetime, timedelta
from unittest.mock import patch

import pyotp
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from . import test_privileged_credentials as credential_tests
from .models import AuthSession, PrivilegedCredentialRecovery as Recovery, PrivilegedUnlockRequest as Unlock, TotpDevice


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False, EMAIL_PROVIDER='smtp',
                   ORGANIZATION_INVITATION_URL='https://api.example.com/organization-admin/activate/',
                   BROWSER_REFRESH_COOKIE_ENABLED=False,
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class PrivilegedUnlockTests(TestCase):
    password = credential_tests.PrivilegedCredentialTests.password
    new_password = credential_tests.PrivilegedCredentialTests.new_password
    fresh_code = credential_tests.PrivilegedCredentialTests.fresh_code
    lock = credential_tests.PrivilegedCredentialTests.lock
    request_reset = credential_tests.PrivilegedCredentialTests.request_reset
    decide_reset = credential_tests.PrivilegedCredentialTests.decide_reset
    authorized = credential_tests.PrivilegedCredentialTests.authorized
    setup_secret = credential_tests.PrivilegedCredentialTests.setup_secret

    def setUp(self):
        credential_tests.PrivilegedCredentialTests.setUp(self)
        self.unlock_maker = reverse('platform_admin:privileged_unlock')
        self.unlock_checker = reverse('platform_security:privileged_unlock')

    def complete(self):
        ticket, seed = self.setup_secret(self.authorized())
        otp = pyotp.TOTP(seed).generate_otp(int(self.clock.timestamp())//30)
        response = self.client.post(self.recover_url,{'stage':'COMPLETE','ticket':ticket,'password':self.new_password,'otp':otp})
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.context['completed'])
        return seed

    def request_unlock(self):
        self.clock += timedelta(seconds=31)
        return self.platform_client.post(self.unlock_maker,{'target':Recovery.objects.latest('pk').pk,'action':'REQUEST','note':'Investigation completed','otp':self.fresh_code(self.platform)})

    def decision(self, action='APPROVE', **overrides):
        self.clock += timedelta(seconds=31)
        data = {'target':Unlock.objects.latest('pk').pk,'action':action,'note':'Independent remediation check','otp':self.fresh_code(self.officer)}
        return self.officer_client.post(self.unlock_checker,{**data,**overrides})

    def test_complete_unlock_requires_fresh_login(self):
        seed = self.complete()
        self.assertEqual(self.request_unlock().status_code,302)
        self.admin.refresh_from_db(); self.assertIsNotNone(self.admin.security_locked_at)
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.decision().status_code,302)
        self.admin.refresh_from_db(); self.incident.refresh_from_db()
        self.assertIsNone(self.admin.security_locked_at)
        self.assertEqual(self.incident.status,'RESOLVED')
        self.assertIsNotNone(self.incident.resolved_at)
        self.assertEqual(Unlock.objects.get().status,'APPROVED')
        self.assertFalse(AuthSession.objects.filter(user=self.admin,revoked_at__isnull=True).exists())
        # Django's test clock advances for each fresh TOTP. PyJWT normally
        # validates against its own real clock; synchronize only in this test.
        test_case = self

        class SimulatedJWTDateTime(datetime):
            @classmethod
            def now(cls, tz=None):
                if tz is None:
                    return test_case.clock.astimezone().replace(tzinfo=None)
                return test_case.clock.astimezone(tz)

        with patch('jwt.api_jwt.datetime', SimulatedJWTDateTime):
            self.api.credentials(HTTP_AUTHORIZATION=f'Bearer {self.access}')
            self.assertEqual(self.api.get('/api/auth/me/').status_code,401)
            self.api.credentials()
            self.assertEqual(self.api.post('/api/auth/refresh/',{'refresh':self.refresh},format='json').status_code,401)
            self.clock += timedelta(seconds=31)
            login = self.api.post('/api/auth/login/',{'email':self.admin.email,'password':self.new_password},format='json')
            self.assertEqual(login.status_code,202,login.data)
            otp = pyotp.TOTP(seed).generate_otp(int(self.clock.timestamp())//30)
            result = self.api.post('/api/auth/mfa/verify/',{'challenge':login.data['challenge'],'code':otp},format='json')
            self.assertEqual(result.status_code,200,result.data)
            self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {result.data['access']}")
            self.assertEqual(self.api.get('/api/auth/me/').status_code,200)
            self.api.credentials()
        self.assertEqual(self.decision().status_code,409)

    def test_incomplete_replacement_cannot_request_unlock(self):
        self.assertEqual(self.request_reset().status_code,302)
        self.assertEqual(self.request_unlock().status_code,409)
        self.assertFalse(Unlock.objects.exists())

    def test_separation_and_rejection_preserve_lock(self):
        self.complete(); self.assertEqual(self.request_unlock().status_code,302)
        item = Unlock.objects.get()
        self.assertEqual(self.platform_client.post(self.unlock_maker,{'target':item.pk,'action':'APPROVE','note':'Forbidden','otp':self.fresh_code(self.platform)}).status_code,403)
        self.assertEqual(self.decision('REJECT').status_code,302)
        self.admin.refresh_from_db(); item.refresh_from_db()
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertEqual(item.status,'REJECTED')
        self.assertEqual(self.request_unlock().status_code,302)

    def test_changed_authenticator_blocks_pending_unlock(self):
        self.complete(); self.assertEqual(self.request_unlock().status_code,302)
        TotpDevice.objects.filter(user=self.admin).update(confirmed_at=timezone.now()+timedelta(seconds=1))
        self.assertEqual(self.decision().status_code,409)
        self.admin.refresh_from_db(); self.assertIsNotNone(self.admin.security_locked_at)

    def test_expired_or_revoked_initiator_blocks_unlock(self):
        self.complete(); self.assertEqual(self.request_unlock().status_code,302)
        self.platform.is_active=False; self.platform.save(update_fields=['is_active'])
        self.assertEqual(self.decision().status_code,409)
        self.platform.is_active=True; self.platform.save(update_fields=['is_active'])
        Unlock.objects.update(requested_at=self.clock-timedelta(hours=25))
        self.assertEqual(self.decision().status_code,409)
        self.admin.refresh_from_db(); self.assertIsNotNone(self.admin.security_locked_at)

    def test_notification_failure_does_not_reverse_unlock(self):
        self.complete(); self.assertEqual(self.request_unlock().status_code,302)
        with patch('accounts.privileged_unlock.send_mail',side_effect=RuntimeError('simulated email failure')):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.decision().status_code,302)
        self.admin.refresh_from_db(); self.assertIsNone(self.admin.security_locked_at)
