from datetime import timedelta
import pyotp
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from .models import AuthSession, MfaLoginChallenge, TotpDevice, User


@override_settings(STAFF_TOTP_REQUIRED=True, ACTION_QUOTA_ENABLED=False)
class MfaLoginTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email='mfa@example.com', password='StrongTest@123', role='SALES')

    def login(self):
        return self.client.post('/api/auth/login/', {'email': self.user.email, 'password': 'StrongTest@123'}, format='json')

    def verify(self, data, code):
        return self.client.post('/api/auth/mfa/verify/', {'challenge': data['challenge'], 'code': code}, format='json')

    def enroll(self):
        start = self.login()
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
        start = self.login().data
        self.assertEqual(self.verify(start, 'abcdef').status_code, 401)
        self.assertEqual(self.verify(start, 'abcdef').status_code, 429)
        self.assertEqual(self.login().status_code, 429)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())

    def test_expired_and_replaced_challenges_rejected(self):
        first = self.login().data
        second = self.login().data
        code = pyotp.TOTP(first['setup_key']).now()
        self.assertEqual(self.verify(first, code).status_code, 401)
        MfaLoginChallenge.objects.filter(user=self.user).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.verify(second, code).status_code, 401)

    def test_password_change_invalidates_challenge(self):
        start = self.login().data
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
