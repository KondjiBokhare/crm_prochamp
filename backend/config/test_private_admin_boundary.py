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
        self.app_stub = app
        self.app = wrap(app, 'clay.example.ts.net', 'a'*64, {'operator@example.com'}, {'/platform-admin': 'operator@example.com'})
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
        self.assertEqual(self.seen['techgear.tailscale_login'], 'operator@example.com')

    def test_denials(self):
        for changes in ({'REMOTE_ADDR':'100.64.0.1'}, {'HTTP_HOST':'localhost'},
                        {'HTTP_X_FORWARDED_PROTO':'http'}, {'HTTP_TAILSCALE_USER_LOGIN':''},
                        {'HTTP_TAILSCALE_USER_LOGIN':'other@example.com'}, {'PATH_INFO':'/api/auth/login/'},
                        {'PATH_INFO':'/platform-admin-other/'}, {'PATH_INFO':'/organization-admin/activate/'}):
            with self.subTest(changes=changes):
                self.call(**changes)
                self.assertEqual(self.status, '404 Not Found')
                self.assertIsNone(self.seen)

    def test_cross_role_and_root_denied(self):
        for path in ('/admin/', '/platform-security/'):
            self.call(PATH_INFO=path)
            self.assertEqual(self.status, '404 Not Found')

    def test_maintenance_identity_expiry_and_isolation(self):
        from config.root_maintenance import MaintenanceWindow
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        with TemporaryDirectory() as directory:
            window = MaintenanceWindow('test-window', 'operator@example.com', 100, 100,
                                       Path(directory) / 'audit.jsonl')
            self.app = wrap(self.app_stub, 'clay.example.ts.net', 'a'*64,
                            {'operator@example.com', 'other@example.com'}, {}, window)
            with patch('config.root_maintenance.time.time', return_value=99), patch('config.root_maintenance.time.monotonic', return_value=99):
                self.call(PATH_INFO='/admin/')
                self.assertEqual(self.status, '200 OK')
                self.assertIn('root_request_admitted', window.audit_path.read_text())
                self.call(PATH_INFO='/platform-admin/')
                self.assertEqual(self.status, '404 Not Found')
                self.call(PATH_INFO='/admin/', HTTP_TAILSCALE_USER_LOGIN='other@example.com')
                self.assertEqual(self.status, '404 Not Found')
            with patch('config.root_maintenance.time.time', return_value=100), patch('config.root_maintenance.time.monotonic', return_value=99):
                self.call(PATH_INFO='/admin/')
                self.assertEqual(self.status, '404 Not Found')
            with patch('config.root_maintenance.time.time', return_value=99), patch('config.root_maintenance.time.monotonic', return_value=100):
                self.call(PATH_INFO='/static/admin/css/base.css')
                self.assertEqual(self.status, '404 Not Found')

    def test_audit_failure_denies_root(self):
        from unittest.mock import Mock
        window = Mock(login='operator@example.com')
        window.active.return_value = True
        window.audit.side_effect = OSError('unavailable')
        self.app = wrap(self.app_stub, 'clay.example.ts.net', 'a'*64,
                        {'operator@example.com'}, {}, window)
        self.call(PATH_INFO='/admin/')
        self.assertEqual(self.status, '404 Not Found')
        self.assertIsNone(self.seen)

    def test_missing_mapping_denies_and_internal_identity_overwritten(self):
        self.app = wrap(self.app_stub, 'clay.example.ts.net', 'a'*64,
                        {'operator@example.com'}, {})
        self.call(PATH_INFO='/platform-admin/')
        self.assertEqual(self.status, '404 Not Found')
        self.call(PATH_INFO='/static/admin/css/base.css', **{'techgear.tailscale_login': 'forged'})
        self.assertEqual(self.status, '200 OK')
        self.assertEqual(self.seen['techgear.tailscale_login'], 'operator@example.com')

    def test_open_window_limits_and_no_reopening(self):
        from config import root_maintenance
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        with TemporaryDirectory() as directory, patch.object(root_maintenance, 'window', None):
            path = Path(directory) / 'audit.jsonl'
            for minutes in (0, 11, True):
                with self.assertRaises(ValueError):
                    root_maintenance.open_window('root@example.com', minutes, 'Maintenance test', path)
            window = root_maintenance.open_window('root@example.com', 5, 'Maintenance test', path)
            self.assertTrue(window.active())
            self.assertIn('opened', path.read_text())
            with self.assertRaises(ValueError):
                root_maintenance.open_window('root@example.com', 5, 'Maintenance test', path)

    def test_approved_device_mode_admits_both_platform_paths_not_root(self):
        self.app = wrap(self.app_stub, 'clay.example.ts.net', 'a'*64,
                        {'operator@example.com'}, {'/platform-admin': 'admin@example.com',
                        '/platform-security': 'security@example.com'}, approved_devices=True)
        for path in ('/platform-admin/', '/platform-security/'):
            self.call(PATH_INFO=path)
            self.assertEqual(self.status, '200 OK')
        for changes in ({'PATH_INFO': '/admin/'}, {'PATH_INFO': '/api/'},
                        {'HTTP_TAILSCALE_USER_LOGIN': 'unapproved@example.com'},
                        {'REMOTE_ADDR': '100.64.0.2'}, {'HTTP_TAILSCALE_USER_LOGIN': ''}):
            self.call(**changes)
            self.assertEqual(self.status, '404 Not Found')

    def test_approved_device_root_window_still_isolated_and_expires(self):
        from unittest.mock import Mock
        window = Mock(login='root@example.com')
        window.active.return_value = True
        self.app = wrap(self.app_stub, 'clay.example.ts.net', 'a'*64,
                        {'operator@example.com', 'other@example.com'}, {}, window, approved_devices=True,
                        developer_login='operator@example.com')
        self.call(PATH_INFO='/admin/')
        self.assertEqual(self.status, '200 OK')
        window.audit.assert_called_once_with('root_request_admitted', gateway_login='operator@example.com', method='')
        self.call(PATH_INFO='/platform-admin/')
        self.assertEqual(self.status, '404 Not Found')
        self.call(PATH_INFO='/admin/', HTTP_TAILSCALE_USER_LOGIN='unknown@example.com')
        self.assertEqual(self.status, '404 Not Found')
        self.call(PATH_INFO='/admin/', HTTP_TAILSCALE_USER_LOGIN='other@example.com')
        self.assertEqual(self.status, '404 Not Found')
        self.call(PATH_INFO='/static/admin/css/base.css', HTTP_TAILSCALE_USER_LOGIN='other@example.com')
        self.assertEqual(self.status, '404 Not Found')
        window.active.return_value = False
        self.call(PATH_INFO='/admin/')
        self.assertEqual(self.status, '404 Not Found')
