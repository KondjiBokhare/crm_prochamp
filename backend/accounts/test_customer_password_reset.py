"""Exercise the real unauthenticated customer reset endpoints."""
from datetime import datetime, timedelta
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from .customer_password_reset import tokens
from .models import AuthSession, CustomerEmailLogin, RefreshToken, User
from .views import issue_session_tokens


@override_settings(EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   FRONTEND_BASE_URL='https://shop.example.com', PASSWORD_RESET_TIMEOUT=900,
                   CUSTOMER_EMAIL_OTP_REQUIRED=True, BROWSER_REFRESH_COOKIE_ENABLED=False,
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class CustomerPasswordResetTests(APITestCase):
    old_password = 'OriginalCustomer!827'
    new_password = 'ReplacementPassword!953'

    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email='customer@example.com', password=self.old_password)

    def request_link(self, email=None):
        return self.client.post('/api/auth/password-reset/request/', {'email': email or self.user.email}, format='json')

    def confirm(self, token, uid=None, password=None):
        return self.client.post('/api/auth/password-reset/confirm/', {
            'uid': str(self.user.pk if uid is None else uid), 'token': token,
            'password': self.new_password if password is None else password}, format='json')

    def test_real_email_link_redeems_once_and_revokes_sessions(self):
        access, refresh = issue_session_tokens(self.user, customer_email_verified=True)
        CustomerEmailLogin.objects.create(user=self.user, token_digest='a'*64, code_digest='b'*64,
                                          password_digest='c'*64, expires_at=timezone.now()+timedelta(minutes=5))
        result = self.request_link()
        self.assertEqual(result.status_code, 202)
        self.assertEqual(result['Cache-Control'], 'no-store')
        self.assertNotIn('token', result.data)
        link = next(line for line in mail.outbox[-1].body.splitlines() if line.startswith('https://'))
        parsed = urlsplit(link)
        self.assertEqual((parsed.netloc, parsed.path, parsed.query), ('shop.example.com', '/reset-password', ''))
        params = parse_qs(parsed.fragment)
        token = params['token'][0]
        self.assertEqual(params['uid'][0], str(self.user.pk))
        self.assertEqual(self.confirm(token).status_code, 200)
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.new_password))
        self.assertFalse(self.user.check_password(self.old_password))
        self.assertEqual(self.confirm(token).status_code, 400)
        self.assertFalse(AuthSession.objects.filter(user=self.user, revoked_at__isnull=True).exists())
        self.assertFalse(RefreshToken.objects.filter(user=self.user, revoked_at__isnull=True).exists())
        self.assertIsNone(CustomerEmailLogin.objects.get(user=self.user).token_digest)
        self.assertEqual(self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer '+access).status_code, 401)
        self.assertEqual(self.client.post('/api/auth/refresh/', {'refresh': refresh}, format='json').status_code, 401)

    def test_staff_and_unknown_generic_response_no_mail(self):
        staff = User.objects.create_user(email='staff@example.com', password=self.old_password, role='ADMIN')
        staff_response = self.request_link(staff.email)
        unknown_response = self.request_link('missing@example.com')
        self.assertEqual(staff_response.status_code, 202)
        self.assertEqual(staff_response.data, unknown_response.data)
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(self.confirm(tokens.make_token(staff), uid=staff.pk).status_code, 400)

    def test_ineligible_customers_never_reset(self):
        for flags in ({'is_active': False}, {'security_locked_at': timezone.now()}, {'is_staff': True}, {'is_superuser': True}):
            User.objects.filter(pk=self.user.pk).update(is_active=True, security_locked_at=None, is_staff=False, is_superuser=False)
            User.objects.filter(pk=self.user.pk).update(**flags)
            self.user.refresh_from_db()
            cache.clear()
            self.assertEqual(self.request_link().status_code, 202)
            self.assertEqual(self.confirm(tokens.make_token(self.user)).status_code, 400)
        self.assertEqual(len(mail.outbox), 0)

    def test_expiry_role_email_and_password_binding(self):
        with patch.object(tokens, '_now', return_value=datetime(2026, 1, 1)):
            expired = tokens.make_token(self.user)
        with patch.object(tokens, '_now', return_value=datetime(2026, 1, 1, 0, 16)):
            self.assertEqual(self.confirm(expired).status_code, 400)
        token = tokens.make_token(self.user)
        self.user.email = 'changed@example.com'
        self.user.save(update_fields=['email'])
        self.assertEqual(self.confirm(token).status_code, 400)
        token = tokens.make_token(self.user)
        self.user.role = 'ADMIN'
        self.user.save(update_fields=['role'])
        self.assertEqual(self.confirm(token).status_code, 400)

    def test_bad_password_does_not_consume_token(self):
        token = tokens.make_token(self.user)
        self.assertEqual(self.confirm(token, password='short').status_code, 400)
        self.assertEqual(self.confirm(token, password='123456789012').status_code, 400)
        response = self.confirm(token)
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('access', response.data)
        self.assertNotIn('refresh', response.data)

    def test_delivery_failure_and_cooldown(self):
        with patch('accounts.customer_password_reset.deliver', side_effect=RuntimeError('provider unavailable')) as deliver:
            first = self.request_link()
            second = self.request_link(self.user.email.upper())
            self.assertEqual(first.status_code, 202)
            self.assertEqual(first.data, second.data)
            deliver.assert_called_once()

    def test_invalid_payloads_are_rejected(self):
        self.assertEqual(self.client.post('/api/auth/password-reset/request/', [], format='json').status_code, 400)
        self.assertEqual(self.client.post('/api/auth/password-reset/confirm/', [], format='json').status_code, 400)
        self.assertEqual(self.confirm('invalid', uid='9999999999999999999').status_code, 400)
