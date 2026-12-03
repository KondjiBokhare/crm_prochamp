"""Independent credential replacement must never unlock the target."""
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from . import test_privileged_incidents as incident_tests
from .mfa_service import cipher, digest
from .models import AuthSession, PrivilegedAccountIncident, PrivilegedCredentialRecovery as Recovery, TotpDevice
from .views import issue_session_tokens


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False, EMAIL_PROVIDER='smtp',
                   ORGANIZATION_INVITATION_URL='https://api.example.com/organization-admin/activate/',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class PrivilegedCredentialTests(TestCase):
    password = incident_tests.PrivilegedIncidentTests.password
    fresh_code = incident_tests.PrivilegedIncidentTests.fresh_code
    lock = incident_tests.PrivilegedIncidentTests.lock
    new_password = 'Unique-New-Credential!4057'

    def setUp(self):
        incident_tests.PrivilegedIncidentTests.setUp(self)
        self.clock = timezone.now()
        clock = patch('django.utils.timezone.now', side_effect=lambda:self.clock)
        clock.start(); self.addCleanup(clock.stop)
        self.maker_url = reverse('platform_admin:privileged_credentials')
        self.checker_url = reverse('platform_security:privileged_credentials')
        self.recover_url = reverse('organization-admin-recover')
        self.api = APIClient()
        self.access, self.refresh = issue_session_tokens(self.admin, mfa_verified=True)
        self.clock += timedelta(seconds=31)
        self.assertEqual(self.lock().status_code,302)
        self.incident = PrivilegedAccountIncident.objects.get()
        self.clock += timedelta(seconds=31)
        self.assertEqual(self.officer_client.post(self.officer_url, {'target':self.incident.pk,'action':'REVIEW','note':'Contained','otp':self.fresh_code(self.officer)}).status_code,302)

    def request_reset(self):
        self.clock += timedelta(seconds=31)
        return self.platform_client.post(self.maker_url, {'target':self.incident.pk,'action':'REQUEST','note':'Verified offline identity','otp':self.fresh_code(self.platform)})

    def decide_reset(self, action='APPROVE'):
        self.clock += timedelta(seconds=31)
        return self.officer_client.post(self.checker_url, {'target':Recovery.objects.latest('pk').pk,'action':action,'note':'Independent identity verified','otp':self.fresh_code(self.officer)})

    def authorized(self):
        self.assertEqual(self.request_reset().status_code,302)
        self.assertEqual(self.decide_reset().status_code,302)
        body = mail.outbox[-1].body
        self.assertIn('https://api.example.com' + self.recover_url, body.splitlines())
        self.assertIn('15 minutes', body)
        self.assertIn('separate unlock approval', body)
        raw = body.split('\n\n')[1].strip()
        self.assertEqual(Recovery.objects.get().token_digest,digest(raw))
        self.assertNotEqual(Recovery.objects.get().token_digest,raw)
        return raw

    def setup_secret(self, raw):
        response = self.client.post(self.recover_url, {'stage':'START','code':raw})
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.context['setup'])
        self.assertIn('no-store',response['Cache-Control'])
        return response.context['ticket'], response.context['setup_key']

    def test_complete_rotates_credentials_and_keeps_locked(self):
        raw = self.authorized()
        ticket, seed = self.setup_secret(raw)
        self.assertEqual(self.client.post(self.recover_url, {'stage':'START','code':raw}).status_code,400)
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password(self.password))
        self.assertEqual(cipher().decrypt(self.admin.totp_device.encrypted_secret.encode()).decode(),self.seeds[self.admin.pk])
        code = pyotp.TOTP(seed).generate_otp(int(self.clock.timestamp())//30)
        response = self.client.post(self.recover_url, {'stage':'COMPLETE','ticket':ticket,'password':self.new_password,'otp':code})
        self.assertEqual(response.status_code,200)
        self.assertTrue(response.context['completed'])
        self.admin.refresh_from_db()
        self.assertTrue(self.admin.check_password(self.new_password))
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertEqual(cipher().decrypt(TotpDevice.objects.get(user=self.admin).encrypted_secret.encode()).decode(),seed)
        self.assertFalse(AuthSession.objects.filter(user=self.admin, revoked_at__isnull=True).exists())
        self.assertFalse(self.admin.refresh_tokens.filter(revoked_at__isnull=True).exists())
        self.assertFalse(self.admin.totp_device.recovery_codes.exists())
        item=Recovery.objects.get(); self.assertEqual(item.status,'COMPLETED'); self.assertEqual(item.token_digest,''); self.assertEqual(item.encrypted_secret,'')
        self.assertEqual(self.client.post(self.recover_url, {'stage':'COMPLETE','ticket':ticket,'password':self.new_password,'otp':code}).status_code,400)
        self.assertEqual(self.api.post('/api/auth/login/', {'email':self.admin.email,'password':self.new_password},format='json').status_code,403)

    def test_separate_approval_and_rejection(self):
        self.assertEqual(self.request_reset().status_code,302)
        item=Recovery.objects.get()
        self.assertEqual(self.platform_client.post(self.maker_url, {'target':item.pk,'action':'APPROVE','note':'Forbidden','otp':self.fresh_code(self.platform)}).status_code,403)
        self.assertEqual(self.decide_reset('REJECT').status_code,302)
        item.refresh_from_db(); self.assertEqual(item.status,'REJECTED'); self.assertEqual(item.token_digest,'')
        self.assertEqual(self.client.post(self.recover_url,{'stage':'START','code':'x'*43}).status_code,400)

    def test_expired_or_revoked_authority_blocks_redeem(self):
        raw=self.authorized()
        self.officer.is_active=False; self.officer.save(update_fields=['is_active'])
        self.assertEqual(self.client.post(self.recover_url,{'stage':'START','code':raw}).status_code,400)
        self.officer.is_active=True; self.officer.save(update_fields=['is_active'])
        self.clock += timedelta(minutes=16)
        self.assertEqual(self.client.post(self.recover_url,{'stage':'START','code':raw}).status_code,400)

    def test_email_failure_does_not_activate_code(self):
        self.assertEqual(self.request_reset().status_code,302)
        with patch('accounts.privileged_credentials.deliver',return_value=False):
            self.assertEqual(self.decide_reset().status_code,503)
        item=Recovery.objects.get(); self.assertEqual(item.status,'PENDING_APPROVAL'); self.assertEqual(item.token_digest,'')

    def test_wrong_totp_does_not_change_credentials(self):
        raw=self.authorized(); ticket, seed=self.setup_secret(raw)
        current=int(self.clock.timestamp())//30
        valid={pyotp.TOTP(seed).generate_otp(i) for i in (current-1,current,current+1)}
        wrong=next(f'{i:06d}' for i in range(4) if f'{i:06d}' not in valid)
        for _ in range(5):
            result=self.client.post(self.recover_url,{'stage':'COMPLETE','ticket':ticket,'password':self.new_password,'otp':wrong})
        self.assertEqual(result.status_code,429)
        self.admin.refresh_from_db(); self.assertTrue(self.admin.check_password(self.password)); self.assertIsNotNone(self.admin.security_locked_at)
        self.assertEqual(Recovery.objects.get().status,'EXPIRED')
