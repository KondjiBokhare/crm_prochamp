"""Recovery email links use a configured public origin, not the private gateway."""
from types import SimpleNamespace
from unittest.mock import patch

from django.core import mail
from django.test import SimpleTestCase, override_settings
from django.urls import reverse

from .privileged_credentials import deliver, recovery_email_url


@override_settings(DEBUG=False, ADMIN_GATEWAY_MODE='private',
                   ORGANIZATION_INVITATION_URL='https://api.example.com/organization-admin/activate/',
                   EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PrivilegedRecoveryEmailTests(SimpleTestCase):
    user = SimpleNamespace(pk=42, email='admin@example.com')
    code = 'test-only-recovery-code'
    expected_url = 'https://api.example.com/organization-admin/recover/'

    def check_body(self, body):
        self.assertIn(self.expected_url, body.splitlines())
        self.assertEqual(body.split('\n\n')[1].strip(), self.code)
        self.assertIn('15 minutes', body)
        self.assertIn('separate unlock approval', body)
        self.assertNotIn(self.code, self.expected_url)

    def test_smtp_full_link_and_separate_code(self):
        self.assertEqual(recovery_email_url(), 'https://api.example.com' + reverse('organization-admin-recover'))
        self.assertTrue(deliver(self.user, self.code))
        self.assertEqual(mail.outbox[-1].to, [self.user.email])
        self.check_body(mail.outbox[-1].body)

    @override_settings(EMAIL_PROVIDER='apps_script')
    def test_apps_script_full_link_and_separate_code(self):
        with patch('accounts.privileged_credentials.send_with_google_apps_script') as relay:
            self.assertTrue(deliver(self.user, self.code))
        user, subject, body = relay.call_args.args
        self.assertEqual(user, self.user)
        self.check_body(body)

    def test_bad_configuration_never_sends_email(self):
        for url in ('', '/organization-admin/activate/',
                    'http://api.example.com/organization-admin/activate/',
                    'https://api.example.com/staff/activate/',
                    'https://user:pass@api.example.com/organization-admin/activate/',
                    'https://api.example.com/organization-admin/activate/?next=elsewhere',
                    'https://api.example.com/organization-admin/activate/#fragment',
                    'https://api.example.com:99999/organization-admin/activate/',
                    'https://api.example.com\\other/organization-admin/activate/',
                    'https://api.example.com\n/organization-admin/activate/'):
            with self.subTest(url=url), override_settings(ORGANIZATION_INVITATION_URL=url):
                with patch('accounts.privileged_credentials.send_mail') as smtp:
                    self.assertFalse(deliver(self.user, self.code))
                    smtp.assert_not_called()

    @override_settings(DEBUG=True, ADMIN_GATEWAY_MODE='loopback',
                       ORGANIZATION_INVITATION_URL='http://127.0.0.1:8000/organization-admin/activate/')
    def test_local_development(self):
        self.assertEqual(recovery_email_url(), 'http://127.0.0.1:8000/organization-admin/recover/')

    @override_settings(DEBUG=True, ADMIN_GATEWAY_MODE='private',
                       ORGANIZATION_INVITATION_URL='http://127.0.0.1:8000/organization-admin/activate/')
    def test_private_gateway_does_not_accept_http(self):
        with self.assertRaises(ValueError):
            recovery_email_url()
