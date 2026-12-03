"""Real API cookie transport, explicit CSRF enforcement and replay regressions."""
import re

import pyotp
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from .browser_refresh import COOKIE_PATH, cookie_name
from .mfa_service import cipher
from .models import AuthSession, Organization, TotpDevice, User


@override_settings(BROWSER_REFRESH_COOKIE_ENABLED=True, BROWSER_REFRESH_COOKIE_SECURE=False,
                   CSRF_COOKIE_SECURE=False, CSRF_TRUSTED_ORIGINS=['http://127.0.0.1:5173'],
                   ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=False,
                   CUSTOMER_EMAIL_OTP_REQUIRED=False, EMAIL_PROVIDER='smtp',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class BrowserRefreshTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient(enforce_csrf_checks=True)
        self.org = Organization.objects.create(name='Cookie auth test tenant')
        self.user = User.objects.create_user(email='cookie@example.com', password='StrongTest@123',
                                            role='SALES', organization=self.org)

    def post(self, path, body, **kwargs):
        csrf = self.client.get('/api/auth/csrf/', secure=kwargs.get('secure', False))
        self.assertEqual(csrf.status_code, 200, csrf.content)
        return self.client.post('/api/auth/' + path + '/', body, format='json',
                                HTTP_X_CSRFTOKEN=csrf.json()['csrf_token'], **kwargs)

    def login(self, **kwargs):
        return self.post('login', {'email': self.user.email, 'password': 'StrongTest@123'}, **kwargs)

    def pair(self):
        result = self.login()
        self.assertEqual(result.status_code, 200, result.data)
        self.assertNotIn('refresh', result.data)
        self.assertIn('session_scope', result.data)
        return result

    def me(self, access):
        return self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer ' + access).status_code

    def test_login_sets_host_only_httponly_cookie_and_not_json_refresh(self):
        result = self.pair()
        cookie = result.cookies[cookie_name()]
        self.assertTrue(cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'Strict')
        self.assertEqual(cookie['path'], COOKIE_PATH)
        self.assertFalse(cookie['domain'])
        self.assertGreater(int(cookie['max-age']), 0)
        self.assertIn('no-store', result['Cache-Control'])
        self.assertEqual(self.me(result.data['access']), 200)
        # A refresh cookie is not an access credential for CRM endpoints.
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 401)

    def test_missing_csrf_and_untrusted_origin_are_rejected_before_login(self):
        body = {'email': self.user.email, 'password': 'StrongTest@123'}
        self.assertEqual(self.client.post('/api/auth/login/', body, format='json').status_code, 403)
        self.assertEqual(self.post('login', body, HTTP_ORIGIN='https://untrusted.example').status_code, 403)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())
        self.assertEqual(self.post('login', body, HTTP_ORIGIN='http://127.0.0.1:5173').status_code, 200)

    def test_refresh_and_logout_require_csrf_and_reject_body_jwt(self):
        result = self.pair()
        body = {'session_scope': result.data['session_scope']}
        refresh = self.client.cookies[cookie_name()].value
        self.assertEqual(self.client.post('/api/auth/refresh/', body, format='json').status_code, 403)
        self.assertEqual(self.client.post('/api/auth/logout/', body, format='json').status_code, 403)
        self.assertEqual(self.post('refresh', {'refresh':refresh}).status_code, 400)
        self.assertEqual(self.post('logout', {'refresh':refresh}).status_code, 400)
        self.assertEqual(self.me(result.data['access']), 200)

    def test_refresh_rotates_cookie_and_logout_revokes_both_access_tokens(self):
        first = self.pair()
        old_cookie = self.client.cookies[cookie_name()].value
        body = {'session_scope': first.data['session_scope']}
        second = self.post('refresh', body)
        self.assertEqual(second.status_code, 200, second.data)
        self.assertNotIn('refresh', second.data)
        self.assertEqual(second.data['session_scope'], body['session_scope'])
        self.assertNotEqual(self.client.cookies[cookie_name()].value, old_cookie)
        result = self.post('logout', body)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(str(result.cookies[cookie_name()]['max-age']), '0')
        self.assertEqual(self.me(first.data['access']), 401)
        self.assertEqual(self.me(second.data['access']), 401)

    def test_stale_tab_cannot_refresh_or_revoke_new_login(self):
        first, second = self.pair(), self.pair()
        new_cookie = self.client.cookies[cookie_name()].value
        stale = {'session_scope': first.data['session_scope']}
        for path in ('refresh', 'logout'):
            result = self.post(path, stale)
            self.assertEqual(result.status_code, 401, result.data)
            self.assertNotIn(cookie_name(), result.cookies)
            self.assertEqual(self.client.cookies[cookie_name()].value, new_cookie)
        self.assertEqual(self.me(second.data['access']), 200)

    def test_old_cookie_replay_revokes_the_affected_session(self):
        first = self.pair()
        body = {'session_scope': first.data['session_scope']}
        old = self.client.cookies[cookie_name()].value
        second = self.post('refresh', body)
        self.assertEqual(second.status_code, 200, second.data)
        self.client.cookies[cookie_name()] = old
        replay = self.post('refresh', body)
        self.assertEqual(replay.status_code, 401, replay.data)
        self.assertEqual(self.me(first.data['access']), 401)
        self.assertEqual(self.me(second.data['access']), 401)

    @override_settings(STAFF_TOTP_REQUIRED=True)
    def test_staff_mfa_issues_cookie_only_after_totp(self):
        totp = pyotp.TOTP(pyotp.random_base32())
        TotpDevice.objects.create(user=self.user, encrypted_secret=cipher().encrypt(totp.secret.encode()).decode(),
                                  confirmed_at=timezone.now())
        start = self.login()
        self.assertEqual(start.status_code, 202, start.data)
        self.assertNotIn(cookie_name(), start.cookies)
        self.assertNotIn('access', start.data)
        body = {'challenge': start.data['challenge'], 'code':totp.now()}
        self.assertEqual(self.client.post('/api/auth/mfa/verify/', body, format='json').status_code, 403)
        done = self.post('mfa/verify', body)
        self.assertEqual(done.status_code, 200, done.data)
        self.assertIn(cookie_name(), done.cookies)
        self.assertNotIn('refresh', done.data)
        self.assertEqual(self.me(done.data['access']), 200)

    @override_settings(CUSTOMER_EMAIL_OTP_REQUIRED=True)
    def test_customer_email_mfa_issues_cookie_only_after_verification(self):
        self.user.role = 'CUSTOMER'
        self.user.save(update_fields=['role'])
        start = self.login()
        self.assertEqual(start.status_code, 202, start.data)
        self.assertNotIn(cookie_name(), start.cookies)
        code = re.search(r'sign-in code is: (\d{6})', mail.outbox[-1].body).group(1)
        done = self.post('mfa/verify', {'challenge':start.data['challenge'], 'code':code})
        self.assertEqual(done.status_code, 200, done.data)
        self.assertNotIn('refresh', done.data)
        self.assertIn(cookie_name(), done.cookies)
        self.assertEqual(self.me(done.data['access']), 200)

    @override_settings(BROWSER_REFRESH_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True)
    def test_secure_mode_requires_https_and_sets_secure_cookie(self):
        self.assertEqual(self.client.get('/api/auth/csrf/').status_code, 403)
        result = self.login(secure=True, HTTP_ORIGIN='https://testserver')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertTrue(cookie_name().startswith('__Secure-'))
        self.assertTrue(result.cookies[cookie_name()]['secure'])
