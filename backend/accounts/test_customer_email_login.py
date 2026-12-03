"""Customer email-only sign-in tests on the real login, MFA and JWT endpoints."""
import re
from datetime import timedelta
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from .models import AuthSession, CustomerEmailLogin, MfaLoginChallenge, Organization, TotpDevice, User
from .views import issue_session_tokens


@override_settings(CUSTOMER_EMAIL_OTP_REQUIRED=True, STAFF_TOTP_REQUIRED=False,
                   BROWSER_REFRESH_COOKIE_ENABLED=False,
                   ACTION_QUOTA_ENABLED=False, MFA_ENCRYPTION_KEY=Fernet.generate_key().decode(), EMAIL_PROVIDER='smtp',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class CustomerEmailLoginTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Email OTP test store')
        self.user = User.objects.create_user(email='customer-email@example.com',
            password='CustomerTest!927', role=User.Role.CUSTOMER, organization=self.org)

    def login(self, **options):
        return self.client.post('/api/auth/login/', {'email': self.user.email,
            'password': 'CustomerTest!927', **options}, format='json')

    def verify(self, challenge, code, **options):
        return self.client.post('/api/auth/mfa/verify/', {'challenge': challenge['challenge'],
            'code': code, **options}, format='json')

    def code(self):
        return re.search(r'sign-in code is: (\d{6})', mail.outbox[-1].body).group(1)

    def start(self):
        result = self.login()
        self.assertEqual(result.status_code, 202, result.data)
        self.assertTrue(result.data['customer_email_otp'])
        return result.data

    def allow_resend(self):
        CustomerEmailLogin.objects.filter(user=self.user).update(sent_at=timezone.now()-timedelta(seconds=61))

    def test_email_only_before_tokens_and_verified_session(self):
        challenge = self.start()
        self.assertEqual(mail.outbox[-1].to, [self.user.email])
        for key in ('setup_key', 'qr_code', 'access', 'refresh', 'recovery_codes'):
            self.assertNotIn(key, challenge)
        self.assertFalse(TotpDevice.objects.filter(user=self.user).exists())
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())
        state = CustomerEmailLogin.objects.get(user=self.user)
        self.assertNotEqual(state.code_digest, self.code())
        self.assertNotEqual(state.token_digest, challenge['challenge'])
        result = self.verify(challenge, self.code())
        self.assertEqual(result.status_code, 200, result.data)
        self.assertNotIn('recovery_codes', result.data)
        session = AuthSession.objects.get(user=self.user)
        self.assertIsNotNone(session.customer_email_verified_at)
        self.assertIsNone(session.mfa_verified_at)
        self.assertEqual(self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer '+result.data['access']).status_code, 200)
        self.assertFalse(TotpDevice.objects.filter(user=self.user).exists())

    def test_repeat_login_and_refresh(self):
        first = self.start()
        pair = self.verify(first, self.code()).data
        refreshed = self.client.post('/api/auth/refresh/', {'refresh': pair['refresh']}, format='json')
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        self.allow_resend()
        second = self.start()
        self.assertNotEqual(first['challenge'], second['challenge'])
        self.assertEqual(len(mail.outbox), 2)
        self.assertEqual(self.verify(second, self.code()).status_code, 200)

    def test_old_password_and_totp_sessions_rejected(self):
        for kwargs in ({}, {'mfa_verified': True}):
            access, refresh = issue_session_tokens(self.user, **kwargs)
            self.assertEqual(self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer '+access).status_code, 401)
            self.assertEqual(self.client.post('/api/auth/refresh/', {'refresh': refresh}, format='json').status_code, 401)

    def test_consumed_code_cannot_be_replayed(self):
        first = self.start()
        code = self.code()
        self.assertEqual(self.verify(first, code).status_code, 200)
        self.assertEqual(self.verify(first, code).status_code, 401)
        self.assertEqual(AuthSession.objects.filter(user=self.user).count(), 1)

    def test_wrong_code_limit_persists_across_resend(self):
        first = self.start()
        for _ in range(4):
            self.assertEqual(self.verify(first, 'invalid').status_code, 401)
        self.allow_resend()
        second = self.start()
        self.assertEqual(self.verify(second, 'invalid').status_code, 401)
        self.assertEqual(self.verify(second, self.code()).status_code, 429)
        self.assertEqual(self.login().status_code, 429)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())

    def test_cooldown_and_replaced_challenge(self):
        first = self.start()
        code = self.code()
        self.assertEqual(self.login().status_code, 429)
        self.assertEqual(len(mail.outbox), 1)
        self.allow_resend()
        second = self.start()
        self.assertEqual(self.verify(first, code).status_code, 401)
        self.assertEqual(self.verify(second, self.code()).status_code, 200)

    def test_send_limit_independent_of_success(self):
        for _ in range(5):
            self.start()
            self.allow_resend()
        self.assertEqual(self.login().status_code, 429)
        self.assertEqual(len(mail.outbox), 5)

    def test_expired_challenge_and_password_change(self):
        first = self.start()
        CustomerEmailLogin.objects.filter(user=self.user).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.verify(first, self.code()).status_code, 401)
        self.allow_resend()
        second = self.start()
        self.user.set_password('DifferentPassword!927')
        self.user.save(update_fields=['password'])
        self.assertEqual(self.verify(second, self.code()).status_code, 401)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())

    def test_invalid_password_inactive_and_locked_accounts(self):
        self.assertEqual(self.login(password='wrong').status_code, 401)
        self.user.is_active = False
        self.user.save(update_fields=['is_active'])
        self.assertEqual(self.login().status_code, 403)
        self.user.is_active = True
        self.user.security_locked_at = timezone.now()
        self.user.save(update_fields=['is_active', 'security_locked_at'])
        self.assertEqual(self.login().status_code, 403)
        self.assertFalse(CustomerEmailLogin.objects.filter(user=self.user).exists())

    def test_email_delivery_failure_grants_no_challenge_or_session(self):
        with patch('accounts.customer_email_login.deliver_login_code', return_value=False):
            result = self.login()
        self.assertEqual(result.status_code, 503, result.data)
        self.assertNotIn('challenge', result.data)
        self.assertIsNone(CustomerEmailLogin.objects.get(user=self.user).token_digest)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())

    def test_customer_cannot_use_staff_recovery_options_or_old_totp(self):
        TotpDevice.objects.create(user=self.user, encrypted_secret='legacy-secret', confirmed_at=timezone.now())
        from .mfa_service import digest, password_digest
        MfaLoginChallenge.objects.create(user=self.user, token_digest=digest('legacy-challenge'),
            password_digest=password_digest(self.user), expires_at=timezone.now()+timedelta(minutes=5))
        self.assertEqual(self.verify({'challenge': 'legacy-challenge'}, '123456').status_code, 401)
        first = self.start()
        for options in ({'recovery': True}, {'assisted': True}, {'replacement_start': True}, {'regenerate': True}):
            self.assertEqual(self.verify(first, self.code(), **options).status_code, 401)
        self.assertEqual(self.verify(first, self.code()).status_code, 200)
        self.assertEqual(AuthSession.objects.filter(user=self.user).count(), 1)

    def test_staff_policy_and_session_proofs_remain_separate(self):
        first = self.start()
        result = self.verify(first, self.code())
        self.assertEqual(result.status_code, 200)
        self.user.role = User.Role.SALES
        self.user.save(update_fields=['role'])
        with override_settings(STAFF_TOTP_REQUIRED=True):
            self.assertEqual(self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer '+result.data['access']).status_code, 401)
            response = self.login()
        self.assertEqual(response.status_code, 202, response.data)
        self.assertTrue(response.data['email_verification_required'])
        self.assertNotIn('customer_email_otp', response.data)
        self.assertTrue(TotpDevice.objects.filter(user=self.user).exists())
