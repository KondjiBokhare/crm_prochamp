from types import SimpleNamespace
from unittest.mock import patch
from django.test import SimpleTestCase, override_settings
from config.razorpay_staging import validate_environment, STAGING_MODULE
from .razorpay_service import enabled


def fixture():
    return dict(RAZORPAY_STAGING_ENABLED='true', DEBUG='False', RENDER='true',
        STAGING_API_HOST='techgear-staging-example.onrender.com', RENDER_SERVICE_TYPE='web',
        RENDER_EXTERNAL_HOSTNAME='techgear-staging-example.onrender.com',
        STAGING_DATABASE_URL='postgresql://user:password@staging-db/example',
        STAGING_CACHE_REDIS_URL='redis://staging-cache:6379',
        STAGING_QUOTA_REDIS_URL='redis://staging-quota:6379',
        RAZORPAY_KEY_ID='rzp_test_fixture', RAZORPAY_KEY_SECRET='fixture-secret',
        RAZORPAY_WEBHOOK_SECRET='w'*32, DJANGO_SECRET_KEY='d'*50, JWT_SIGNING_KEY='j'*32,
        MFA_ENCRYPTION_KEY='fixture', STOREFRONT_ORGANIZATION_ID='1')


class StagingEnvironmentTests(SimpleTestCase):
    def test_explicit_isolated_environment(self):
        validate_environment(fixture())

    def test_reject_unsafe_environment(self):
        for changes in (dict(DEBUG='True'), dict(RAZORPAY_STAGING_ENABLED='false'),
                        dict(RAZORPAY_KEY_ID='rzp_live_fixture'), dict(RAZORPAY_WEBHOOK_SECRET='short'),
                        dict(STAGING_API_HOST='crm-prochamp-api.onrender.com'),
                        dict(RENDER_EXTERNAL_HOSTNAME='wrong.onrender.com'),
                        dict(DATABASE_URL=fixture()['STAGING_DATABASE_URL']),
                        dict(STAGING_QUOTA_REDIS_URL=fixture()['STAGING_CACHE_REDIS_URL']),
                        dict(MFA_ENCRYPTION_KEY='')):
            with self.subTest(changes=tuple(changes)), self.assertRaises(RuntimeError):
                validate_environment({**fixture(), **changes})

    @override_settings(DEBUG=False, RAZORPAY_STAGING_ENABLED=True, STAFF_TOTP_REQUIRED=True,
        ACTION_STEP_UP_REQUIRED=True, SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True,
        SECURE_SSL_REDIRECT=True, RAZORPAY_TEST_ENABLED=True, SECURE_CHECKOUT_ENABLED=True,
        PRODUCT_CREATE_APPROVAL_REQUIRED=True, COUPON_APPROVAL_REQUIRED=True,
        RAZORPAY_KEY_ID='rzp_test_fixture', RAZORPAY_KEY_SECRET='fixture-secret')
    def test_gateway_requires_dedicated_module_and_security(self):
        with patch('crm.razorpay_service.connection', SimpleNamespace(vendor='postgresql')):
            with self.settings(SETTINGS_MODULE='config.settings'):
                self.assertFalse(enabled())
            with self.settings(SETTINGS_MODULE=STAGING_MODULE):
                self.assertTrue(enabled())
                for changes in (dict(RAZORPAY_STAGING_ENABLED=False), dict(STAFF_TOTP_REQUIRED=False),
                                dict(ACTION_STEP_UP_REQUIRED=False), dict(SECURE_SSL_REDIRECT=False),
                                dict(RAZORPAY_KEY_ID='rzp_live_fixture')):
                    with self.settings(**changes):
                        self.assertFalse(enabled())
