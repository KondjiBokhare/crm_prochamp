import unittest
from config.private_admin_boundary import wrap


class BoundaryTests(unittest.TestCase):
    def setUp(self):
        self.seen = None
        self.status = None
        def app(env, start):
            self.seen = env.copy()
            start('200 OK', [])
            return [b'ok']
        self.app = wrap(app, 'clay.example.ts.net', 'a'*64, {'operator@example.com'})
        self.env = {'REMOTE_ADDR': '127.0.0.1', 'HTTP_HOST': 'clay.example.ts.net',
                    'HTTP_X_FORWARDED_PROTO': 'https', 'HTTP_TAILSCALE_USER_LOGIN': 'operator@example.com',
                    'PATH_INFO': '/platform-admin/', 'HTTP_X_TECHGEAR_ADMIN_GATEWAY': 'forged'}

    def call(self, **changes):
        self.app(dict(self.env, **changes), lambda status, headers: setattr(self, 'status', status))

    def test_valid(self):
        self.call(HTTP_X_FORWARDED_FOR='forged')
        self.assertEqual(self.status, '200 OK')
        self.assertEqual(self.seen['HTTP_X_TECHGEAR_ADMIN_GATEWAY'], 'a'*64)
        self.assertEqual(self.seen['wsgi.url_scheme'], 'https')
        self.assertNotIn('HTTP_X_FORWARDED_FOR', self.seen)
        self.assertNotIn('HTTP_TAILSCALE_USER_LOGIN', self.seen)

    def test_denials(self):
        for changes in ({'REMOTE_ADDR':'100.64.0.1'}, {'HTTP_HOST':'localhost'},
                        {'HTTP_X_FORWARDED_PROTO':'http'}, {'HTTP_TAILSCALE_USER_LOGIN':''},
                        {'HTTP_TAILSCALE_USER_LOGIN':'other@example.com'}, {'PATH_INFO':'/api/auth/login/'},
                        {'PATH_INFO':'/platform-admin-other/'}, {'PATH_INFO':'/organization-admin/activate/'}):
            with self.subTest(changes=changes):
                self.call(**changes)
                self.assertEqual(self.status, '404 Not Found')
                self.assertIsNone(self.seen)
