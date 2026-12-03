import unittest
from .local_smtp import local_smtp_overrides


class LocalSmtpTests(unittest.TestCase):
    def test_default_preserves_file_backend(self):
        self.assertEqual(local_smtp_overrides({'EMAIL_HOST_USER': 'prod@example.com'}), {})
        self.assertEqual(local_smtp_overrides({'LOCAL_SMTP_ENABLED': 'false'}), {})

    def test_missing_local_credentials_fail_closed(self):
        with self.assertRaisesRegex(RuntimeError, 'Local SMTP requires'):
            local_smtp_overrides({'LOCAL_SMTP_ENABLED': 'true', 'EMAIL_HOST_PASSWORD': 'production-secret'})
        with self.assertRaises(RuntimeError):
            local_smtp_overrides({'LOCAL_SMTP_ENABLED': 'true', 'LOCAL_SMTP_EMAIL': 'test@example.com'})

    def test_authenticated_tls_and_matching_sender(self):
        config = local_smtp_overrides({'LOCAL_SMTP_ENABLED': 'true', 'LOCAL_SMTP_EMAIL': 'test@example.com',
                                       'LOCAL_SMTP_APP_PASSWORD': 'abcd efgh ijkl mnop', 'EMAIL_HOST': 'other.example.com'})
        self.assertEqual(config['EMAIL_BACKEND'], 'django.core.mail.backends.smtp.EmailBackend')
        self.assertEqual(config['EMAIL_PROVIDER'], 'smtp')
        self.assertEqual(config['EMAIL_HOST'], 'smtp.gmail.com')
        self.assertEqual(config['EMAIL_PORT'], 587)
        self.assertTrue(config['EMAIL_USE_TLS'])
        self.assertFalse(config['EMAIL_USE_SSL'])
        self.assertEqual(config['DEFAULT_FROM_EMAIL'], config['EMAIL_HOST_USER'])
        self.assertEqual(config['EMAIL_HOST_PASSWORD'], 'abcdefghijklmnop')
