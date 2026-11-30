import re
import secrets
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from .mfa_recovery import issue_recovery_codes
from .mfa_service import cipher, digest, password_digest
from .models import AccountRecoveryRequest as Recovery, AuthSession, Organization, TotpDevice, User
from .views import issue_session_tokens


@override_settings(STAFF_TOTP_REQUIRED=True, ACTION_QUOTA_ENABLED=False,
                   EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RecoveryResetTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Reset tenant')
        self.admin = User.objects.create_user(email='review@example.com', role='ADMIN', organization=self.org, crm_permissions=['userManagement'])
        self.approver = User.objects.create_user(email='approve@example.com', role='MANAGEMENT', organization=self.org, security_recovery_approver=True)
        self.user = User.objects.create_user(email='reset@example.com', password='StrongTest@123', role='OPERATIONS', organization=self.org)
        self.old_secret = pyotp.random_base32()
        self.device = TotpDevice.objects.create(user=self.user, encrypted_secret=cipher().encrypt(self.old_secret.encode()).decode(), confirmed_at=timezone.now())
        self.old_codes = issue_recovery_codes(self.device)
        self.access, self.refresh = issue_session_tokens(self.user, mfa_verified=True)
        now = timezone.now()
        self.item = Recovery.objects.create(user=self.user, organization=self.org, method='ASSISTED', status='APPROVED', token_digest=digest(secrets.token_urlsafe(32)), email_digest='', password_digest=password_digest(self.user), verified_at=now, reviewed_by=self.admin, reviewed_at=now, decided_by=self.approver, decided_at=now, expires_at=now+timedelta(hours=24))

    def login(self):
        return self.client.post('/api/auth/login/', {'email': self.user.email, 'password': 'StrongTest@123'}, format='json')

    def verify(self, raw, code='', **options):
        return self.client.post('/api/auth/mfa/verify/', {'challenge': raw, 'code': code, **options}, format='json')

    def begin(self):
        login = self.login()
        self.assertEqual(login.status_code, 202)
        self.assertTrue(login.data['approved_recovery_available'])
        result = self.verify(login.data['challenge'], replacement_start=True)
        self.assertEqual(result.status_code, 202, result.data)
        self.assertNotIn('setup_key', result.data)
        self.assertNotIn('access', result.data)
        return result.data['challenge'], re.search(r'recovery code is: (\d{6})', mail.outbox[-1].body).group(1)

    def setup_new(self):
        raw, code = self.begin()
        result = self.verify(raw, code, replacement_email=True)
        self.assertEqual(result.status_code, 202, result.data)
        self.assertNotIn('access', result.data)
        self.assertNotEqual(raw, result.data['challenge'])
        self.assertEqual(self.verify(raw, code, replacement_email=True).status_code, 401)
        return result.data

    def test_atomic_reset_revokes_sessions_and_codes_without_jwt(self):
        new = self.setup_new()
        self.device.refresh_from_db()
        self.assertEqual(cipher().decrypt(self.device.encrypted_secret.encode()).decode(), self.old_secret)
        self.assertEqual(self.device.recovery_codes.count(), 10)
        result = self.verify(new['challenge'], pyotp.TOTP(new['setup_key']).now(), replacement_totp=True)
        self.assertEqual(result.status_code, 202, result.data)
        self.assertTrue(result.data['recovery_completed'])
        self.assertNotIn('access', result.data)
        self.assertNotIn('refresh', result.data)
        self.device.refresh_from_db()
        self.item.refresh_from_db()
        self.assertEqual(cipher().decrypt(self.device.encrypted_secret.encode()).decode(), new['setup_key'])
        self.assertEqual(self.item.status, 'COMPLETED')
        self.assertEqual(self.item.replacement_secret, '')
        self.assertEqual(self.device.recovery_codes.count(), 0)
        self.assertFalse(AuthSession.objects.filter(user=self.user, revoked_at__isnull=True).exists())
        self.assertEqual(self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer '+self.access).status_code, 401)
        self.assertEqual(self.client.post('/api/auth/refresh/', {'refresh': self.refresh}, format='json').status_code, 401)
        self.assertEqual(self.verify(new['challenge'], pyotp.TOTP(new['setup_key']).now(), replacement_totp=True).status_code, 401)
        login = self.login()
        # Use the next TOTP counter, not the counter consumed during replacement.
        fresh = pyotp.TOTP(new['setup_key']).generate_otp(self.device.last_counter + 1)
        # The reset's accepted counter is the current step, so next is within the accepted window.
        result = self.verify(login.data['challenge'], fresh)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(len(result.data['recovery_codes']), 10)
        self.assertFalse(set(self.old_codes) & set(result.data['recovery_codes']))

    def test_unapproved_or_rejected_cannot_start(self):
        for status in ('PENDING_REVIEW', 'PENDING_APPROVAL', 'REJECTED'):
            Recovery.objects.filter(pk=self.item.pk).update(status=status)
            login = self.login()
            self.assertFalse(login.data['approved_recovery_available'])
            self.assertEqual(self.verify(login.data['challenge'], replacement_start=True).status_code, 401)

    def test_email_proof_required_and_wrong_code_preserves_device(self):
        raw, code = self.begin()
        self.assertEqual(self.verify(raw, '000000', replacement_totp=True).status_code, 401)
        wrong = '000000' if code != '000000' else '111111'
        self.assertEqual(self.verify(raw, wrong, replacement_email=True).status_code, 401)
        self.device.refresh_from_db()
        self.assertEqual(cipher().decrypt(self.device.encrypted_secret.encode()).decode(), self.old_secret)
        self.assertTrue(AuthSession.objects.filter(user=self.user, revoked_at__isnull=True).exists())

    def test_revoked_approver_blocks_final_reset(self):
        new = self.setup_new()
        User.objects.filter(pk=self.approver.pk).update(security_recovery_approver=False)
        self.assertEqual(self.verify(new['challenge'], pyotp.TOTP(new['setup_key']).now(), replacement_totp=True).status_code, 401)
        self.device.refresh_from_db()
        self.assertEqual(cipher().decrypt(self.device.encrypted_secret.encode()).decode(), self.old_secret)

    def test_expired_or_changed_identity_blocks_completion(self):
        raw, code = self.begin()
        Recovery.objects.filter(pk=self.item.pk).update(replacement_expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.verify(raw, code, replacement_email=True).status_code, 401)
        User.objects.filter(pk=self.user.pk).update(email='changed@example.com')
        self.assertEqual(self.verify(raw, code, replacement_email=True).status_code, 401)

    def test_failed_email_does_not_reset_and_is_rate_limited(self):
        login = self.login()
        with patch('accounts.recovery_reset.deliver_recovery_email', return_value=False):
            self.assertEqual(self.verify(login.data['challenge'], replacement_start=True).status_code, 503)
        self.assertEqual(self.verify(login.data['challenge'], replacement_start=True).status_code, 429)
        self.device.refresh_from_db()
        self.assertEqual(cipher().decrypt(self.device.encrypted_secret.encode()).decode(), self.old_secret)
        self.assertEqual(self.device.recovery_codes.count(), 10)

    def test_approval_from_other_tenant_cannot_reset(self):
        other = Organization.objects.create(name='Other tenant')
        User.objects.filter(pk=self.approver.pk).update(organization=other)
        login = self.login()
        self.assertEqual(self.verify(login.data['challenge'], replacement_start=True).status_code, 401)
