"""Gateway admission tests; application MFA remains a separate boundary."""
from unittest.mock import patch

from django.http import HttpResponse
from django.test import Client, RequestFactory, TestCase, override_settings

from config.admin_gateway import PrivateAdminGatewayMiddleware


PRIVATE_HOST = 'admin.example.test'
PRIVATE_PEER = '10.42.0.7'
# Test fixture only; never configure a predictable value outside tests.
GATEWAY_TOKEN = 'a1' * 32


@override_settings(
    ADMIN_GATEWAY_MODE='private', ADMIN_GATEWAY_HOST=PRIVATE_HOST,
    ADMIN_GATEWAY_TRUSTED_PEERS=[PRIVATE_PEER], ADMIN_GATEWAY_SECRET=GATEWAY_TOKEN,
    ALLOWED_HOSTS=[PRIVATE_HOST, 'public.example.test', 'localhost', '127.0.0.1', 'testserver'],
    USE_X_FORWARDED_HOST=False, SECURE_PROXY_SSL_HEADER=None, SECURE_SSL_REDIRECT=False,
    PLATFORM_ADMIN_ENABLED=True, ROOT_ADMIN_ENABLED=True,
    PLATFORM_LOGIN_LIMIT_ENABLED=False, ACTION_QUOTA_ENABLED=False,
)
class PrivateAdminGatewayTests(TestCase):
    def admitted(self, path, *, method='get', secure=True, client=None, **overrides):
        headers = {'HTTP_HOST': PRIVATE_HOST, 'REMOTE_ADDR': PRIVATE_PEER,
                   'HTTP_X_TECHGEAR_ADMIN_GATEWAY': GATEWAY_TOKEN}
        headers.update(overrides)
        client = self.client if client is None else client
        return getattr(client, method)(path, secure=secure, **headers)

    @override_settings(ADMIN_GATEWAY_MODE='disabled')
    def test_disabled_blocks_all_control_planes_even_with_valid_gateway_headers(self):
        for path in ('/admin', '/admin/', '/admin/login/', '/platform-admin',
                     '/platform-admin/login/', '/platform-admin/action-quota/',
                     '/platform-security', '/platform-security/login/', '/platform-security/incidents/'):
            with self.subTest(path=path):
                for method in ('get', 'post'):
                    response = self.admitted(path, method=method)
                    self.assertEqual(response.status_code, 404)
                    self.assertIn('no-store', response['Cache-Control'])
                    self.assertNotIn('Location', response)

    def test_private_admission_does_not_bypass_application_login(self):
        for path in ('/admin/', '/platform-admin/', '/platform-security/'):
            response = self.admitted(path)
            self.assertEqual(response.status_code, 302)
            self.assertIn(path + 'login/', response['Location'])
            self.assertIn('no-store', response['Cache-Control'])
            login = self.admitted(path + 'login/')
            self.assertEqual(login.status_code, 200)
            self.assertIn('no-store', login['Cache-Control'])
            self.assertNotIn(GATEWAY_TOKEN, login.content.decode())

    def test_missing_wrong_or_malformed_gateway_secret_denied(self):
        for token in ('', 'b2' * 32, GATEWAY_TOKEN + ',' + GATEWAY_TOKEN, 'not-a-token'):
            self.assertEqual(self.admitted('/platform-admin/login/',
                HTTP_X_TECHGEAR_ADMIN_GATEWAY=token).status_code, 404)

    def test_public_or_spoofed_host_denied(self):
        self.assertEqual(self.admitted('/platform-admin/login/', HTTP_HOST='public.example.test',
            HTTP_X_FORWARDED_HOST=PRIVATE_HOST).status_code, 404)
        with override_settings(USE_X_FORWARDED_HOST=True):
            self.assertEqual(self.admitted('/platform-admin/login/', HTTP_HOST='public.example.test',
                HTTP_X_FORWARDED_HOST=PRIVATE_HOST).status_code, 404)

    def test_untrusted_peer_and_forwarded_ip_denied(self):
        for peer in ('203.0.113.8', '10.42.0.8', 'invalid', '', '0.0.0.0'):
            self.assertEqual(self.admitted('/platform-security/login/', REMOTE_ADDR=peer,
                HTTP_X_FORWARDED_FOR=PRIVATE_PEER, HTTP_X_REAL_IP=PRIVATE_PEER).status_code, 404)

    def test_insecure_origin_request_denied(self):
        self.assertEqual(self.admitted('/platform-admin/login/', secure=False,
            HTTP_X_FORWARDED_PROTO='https').status_code, 404)

    def test_bad_configuration_fails_closed(self):
        for changes in ({'ADMIN_GATEWAY_MODE': 'unknown'}, {'ADMIN_GATEWAY_SECRET': ''},
                        {'ADMIN_GATEWAY_SECRET': 'short'}, {'ADMIN_GATEWAY_TRUSTED_PEERS': []},
                        {'ADMIN_GATEWAY_TRUSTED_PEERS': ['0.0.0.0/0']},
                        {'ADMIN_GATEWAY_TRUSTED_PEERS': [PRIVATE_PEER, 'bad-peer']},
                        {'ADMIN_GATEWAY_HOST': ''}, {'ADMIN_GATEWAY_HOST': 'https://' + PRIVATE_HOST}):
            with self.subTest(changes=changes), override_settings(**changes):
                self.assertEqual(self.admitted('/platform-admin/login/').status_code, 404)

    @override_settings(ADMIN_GATEWAY_MODE='loopback')
    def test_local_loopback_access_only(self):
        for host in ('localhost:8000', '127.0.0.1:8000', 'testserver'):
            self.assertEqual(self.admitted('/platform-admin/login/', secure=False,
                HTTP_HOST=host, REMOTE_ADDR='127.0.0.1', HTTP_X_TECHGEAR_ADMIN_GATEWAY='').status_code, 200)
        self.assertEqual(self.admitted('/platform-admin/login/', HTTP_HOST='localhost',
            REMOTE_ADDR='192.0.2.8').status_code, 404)
        self.assertEqual(self.admitted('/platform-admin/login/', HTTP_HOST=PRIVATE_HOST,
            REMOTE_ADDR='127.0.0.1').status_code, 404)

    @override_settings(ADMIN_GATEWAY_MODE='disabled')
    def test_public_routes_not_affected(self):
        response = self.client.get('/health/', HTTP_HOST='public.example.test')
        self.assertEqual(response.status_code, 200)
        # Verify path scope without relying on invitation validity or mail setup.
        middleware = PrivateAdminGatewayMiddleware(lambda request: HttpResponse('public', status=200))
        for path in ('/organization-admin/activate/', '/organization-admin/recover/',
                     '/staff/activate/', '/api/auth/login/', '/api/crm/products/',
                     '/api/storefront/products/', '/static/admin/css/base.css'):
            response = middleware(RequestFactory().get(path))
            self.assertEqual(response.content, b'public')

    def test_denial_precedes_authentication_and_quota_reservations(self):
        with patch('django.contrib.auth.forms.authenticate') as authenticate:
            with patch('accounts.platform_login_limits.reserve_platform_login') as reserve:
                response = self.admitted('/platform-admin/login/', method='post',
                    HTTP_X_TECHGEAR_ADMIN_GATEWAY='')
        self.assertEqual(response.status_code, 404)
        authenticate.assert_not_called()
        reserve.assert_not_called()

    @override_settings(PLATFORM_ADMIN_ENABLED=False, ROOT_ADMIN_ENABLED=False)
    def test_existing_panel_flags_still_enforced_behind_gateway(self):
        for path in ('/admin/login/', '/platform-admin/login/', '/platform-security/login/'):
            self.assertEqual(self.admitted(path).status_code, 404)

    def test_denial_applies_to_every_request_in_same_browser(self):
        browser = Client()
        self.assertEqual(self.admitted('/platform-admin/login/', client=browser).status_code, 200)
        self.assertEqual(self.admitted('/platform-admin/action-quota/', client=browser,
            HTTP_X_TECHGEAR_ADMIN_GATEWAY='').status_code, 404)
