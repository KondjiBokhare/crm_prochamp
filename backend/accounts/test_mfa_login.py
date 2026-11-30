from datetime import timedelta
import pyotp
from django.core.cache import cache
from django.core import mail
import re
from unittest.mock import patch
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from .models import AuthSession, MfaLoginChallenge, TotpDevice, User


@override_settings(STAFF_TOTP_REQUIRED=True, ACTION_QUOTA_ENABLED=False, EMAIL_PROVIDER="smtp", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class MfaLoginTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email='mfa@example.com', password='StrongTest@123', role='SALES')

    def login(self):
        return self.client.post('/api/auth/login/', {'email': self.user.email, 'password': 'StrongTest@123'}, format='json')

    def verify(self, data, code):
        return self.client.post('/api/auth/mfa/verify/', {'challenge': data['challenge'], 'code': code}, format='json')

    def email_code(self):
        return re.search(r"setup code is: (\d{6})", mail.outbox[-1].body).group(1)

    def allow_resend(self):
        TotpDevice.objects.filter(user=self.user).update(enrollment_email_sent_at=timezone.now()-timedelta(seconds=61))

    def email_verified(self):
        first = self.login()
        self.assertEqual(first.status_code, 202, first.data)
        self.assertTrue(first.data['email_verification_required'])
        self.assertNotIn('setup_key', first.data)
        self.assertNotIn('qr_code', first.data)
        self.assertNotIn('access', first.data)
        self.assertNotIn('refresh', first.data)
        start = self.verify(first.data, self.email_code())
        self.assertEqual(start.status_code, 202, start.data)
        self.assertNotEqual(first.data['challenge'], start.data['challenge'])
        return start

    def enroll(self):
        start = self.email_verified()
        self.assertEqual(start.status_code, 202, start.data)
        self.assertNotIn('access', start.data)
        self.assertNotIn('refresh', start.data)
        self.assertTrue(start.data['enrollment_required'])
        secret = start.data['setup_key']
        code = pyotp.TOTP(secret).now()
        done = self.verify(start.data, code)
        self.assertEqual(done.status_code, 200, done.data)
        return start.data, done.data, code

    def test_enrollment_encrypted_and_tokens_only_after_verification(self):
        start, done, code = self.enroll()
        device = TotpDevice.objects.get(user=self.user)
        self.assertNotIn(start['setup_key'], device.encrypted_secret)
        self.assertIsNotNone(device.confirmed_at)
        self.assertIsNotNone(AuthSession.objects.get(user=self.user).mfa_verified_at)
        self.assertEqual(self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer ' + done['access']).status_code, 200)
        self.assertEqual(self.verify(start, code).status_code, 401)

    def test_subsequent_login_hides_secret_and_blocks_otp_replay(self):
        _, _, code = self.enroll()
        next_login = self.login()
        self.assertEqual(next_login.status_code, 202)
        self.assertFalse(next_login.data['enrollment_required'])
        self.assertNotIn('setup_key', next_login.data)
        self.assertNotIn('qr_code', next_login.data)
        self.assertEqual(self.verify(next_login.data, code).status_code, 401)

    def test_attempt_limit_survives_new_challenges(self):
        start = self.login().data
        for _ in range(4):
            self.assertEqual(self.verify(start, 'abcdef').status_code, 401)
        self.allow_resend()
        start = self.login().data
        self.assertEqual(self.verify(start, 'abcdef').status_code, 401)
        self.assertEqual(self.verify(start, 'abcdef').status_code, 429)
        self.assertEqual(self.login().status_code, 429)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())

    def test_expired_and_replaced_challenges_rejected(self):
        first = self.email_verified().data
        self.allow_resend()
        second = self.email_verified().data
        code = pyotp.TOTP(first['setup_key']).now()
        self.assertEqual(self.verify(first, code).status_code, 401)
        MfaLoginChallenge.objects.filter(user=self.user).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.verify(second, code).status_code, 401)

    def test_password_change_invalidates_challenge(self):
        start = self.email_verified().data
        self.user.set_password('ChangedPass@123')
        self.user.save(update_fields=['password'])
        self.assertEqual(self.verify(start, pyotp.TOTP(start['setup_key']).now()).status_code, 401)

    def test_old_password_only_session_rejected_by_policy(self):
        with override_settings(STAFF_TOTP_REQUIRED=False):
            pair = self.login().data
        self.assertEqual(self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer ' + pair['access']).status_code, 401)
        self.assertEqual(self.client.post('/api/auth/refresh/', {'refresh': pair['refresh']}, format='json').status_code, 401)

    def test_customer_login_unchanged(self):
        self.user.role = 'CUSTOMER'
        self.user.save(update_fields=['role'])
        self.assertEqual(self.login().status_code, 200)

    def test_verified_session_refresh_and_enrolled_policy_cannot_be_disabled(self):
        _, pair, _ = self.enroll()
        result = self.client.post('/api/auth/refresh/', {'refresh': pair['refresh']}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        with override_settings(STAFF_TOTP_REQUIRED=False):
            self.assertEqual(self.login().status_code, 202)

    def test_email_proof_rotates_challenge_and_rejects_reuse(self):
        first = self.login().data
        code = self.email_code()
        self.assertNotIn('qr_code', first)
        self.assertNotIn('setup_key', first)
        self.assertEqual(mail.outbox[-1].to, [self.user.email])
        stored = MfaLoginChallenge.objects.get(user=self.user)
        self.assertNotEqual(stored.enrollment_email_digest, code)
        result = self.verify(first, code)
        self.assertEqual(result.status_code, 202)
        self.assertIn('setup_key', result.data)
        self.assertEqual(self.verify(first, code).status_code, 401)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())

    def test_email_cooldown_and_delivery_failure_fail_closed(self):
        with patch('accounts.mfa_service.deliver_enrollment_code', return_value=False):
            result = self.login()
        self.assertEqual(result.status_code, 503)
        self.assertFalse(MfaLoginChallenge.objects.filter(user=self.user).exists())
        self.assertEqual(self.login().status_code, 429)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())
        self.allow_resend()
        self.assertEqual(self.login().status_code, 202)

    def test_enrolled_login_does_not_send_email(self):
        self.enroll()
        sent = len(mail.outbox)
        result = self.login()
        self.assertEqual(result.status_code, 202)
        self.assertFalse(result.data['enrollment_required'])
        self.assertNotIn('email_verification_required', result.data)
        self.assertEqual(len(mail.outbox), sent)

    def test_email_change_invalidates_enrollment_challenge(self):
        first = self.email_verified().data
        self.user.email = 'changed@example.com'
        self.user.save(update_fields=['email'])
        self.assertEqual(self.verify(first, pyotp.TOTP(first['setup_key']).now()).status_code, 401)
