from types import SimpleNamespace
import unittest
from .razorpay_demo import configuration, demo_mode_allowed, REQUIRED_POLICIES


def fixture():
    return dict(RAZORPAY_DEMO_ENABLED='true', DEBUG='False', RENDER='true', RENDER_SERVICE_TYPE='web',
                RENDER_EXTERNAL_HOSTNAME='crm-prochamp-api.onrender.com', RAZORPAY_PRIMARY_ORGANIZATION_ID='1',
                RAZORPAY_DEMO_ORGANIZATION_ID='2', STOREFRONT_ORGANIZATION_ID='2',
                RAZORPAY_DEMO_CUSTOMER_IDS='12,13', RAZORPAY_DEMO_ACCEPT_NEW_ORDERS='true',
                RAZORPAY_KEY_ID='rzp_test_fixture', RAZORPAY_KEY_SECRET='fixture-only', RAZORPAY_WEBHOOK_SECRET='w'*32)


class DemoPolicyTests(unittest.TestCase):
    def test_explicit_opt_in(self):
        config = configuration(fixture())
        self.assertTrue(config['RAZORPAY_TEST_ENABLED'])
        self.assertEqual(config['RAZORPAY_DEMO_CUSTOMER_IDS'], {12, 13})
        self.assertTrue(config['RAZORPAY_DEMO_ACCEPT_NEW_ORDERS'])

    def test_provisioning_and_freeze(self):
        config = configuration({**fixture(), 'RAZORPAY_DEMO_ACCEPT_NEW_ORDERS':'false', 'RAZORPAY_DEMO_CUSTOMER_IDS':''})
        self.assertFalse(config['RAZORPAY_DEMO_ACCEPT_NEW_ORDERS'])

    def test_reject_invalid_config(self):
        for changes in (dict(DEBUG='True'), dict(RENDER='false'), dict(RENDER_SERVICE_TYPE='worker'),
                        dict(RENDER_EXTERNAL_HOSTNAME='other.onrender.com'), dict(RAZORPAY_DEMO_ENABLED='false'),
                        dict(RAZORPAY_KEY_ID='rzp_live_fixture'), dict(RAZORPAY_KEY_SECRET=''),
                        dict(RAZORPAY_WEBHOOK_SECRET='short'), dict(RAZORPAY_PRIMARY_ORGANIZATION_ID='2'),
                        dict(STOREFRONT_ORGANIZATION_ID='1'), dict(RAZORPAY_DEMO_CUSTOMER_IDS=''),
                        dict(RAZORPAY_DEMO_CUSTOMER_IDS='12,bad'), dict(RAZORPAY_DEMO_ACCEPT_NEW_ORDERS='maybe')):
            with self.subTest(fields=tuple(changes)), self.assertRaises(RuntimeError):
                configuration({**fixture(), **changes})

    def test_shared_academic_organization_requires_explicit_opt_in(self):
        env = {**fixture(), 'RAZORPAY_DEMO_ORGANIZATION_ID':'1', 'STOREFRONT_ORGANIZATION_ID':'1'}
        with self.assertRaises(RuntimeError):
            configuration(env)
        config = configuration({**env, 'RAZORPAY_DEMO_SHARED_ORGANIZATION':'true'})
        self.assertTrue(config['RAZORPAY_DEMO_SHARED_ORGANIZATION'])
        self.assertEqual(config['RAZORPAY_DEMO_ORGANIZATION_ID'],1)
        self.assertEqual(config['RAZORPAY_PRIMARY_ORGANIZATION_ID'],1)
        for changes in (dict(RAZORPAY_DEMO_SHARED_ORGANIZATION='maybe'),
                        dict(RAZORPAY_DEMO_ORGANIZATION_ID='2', STOREFRONT_ORGANIZATION_ID='2'),
                        dict(STOREFRONT_ORGANIZATION_ID='2'), dict(RAZORPAY_KEY_ID='rzp_live_fixture')):
            with self.subTest(fields=tuple(changes)), self.assertRaises(RuntimeError):
                configuration({**env, 'RAZORPAY_DEMO_SHARED_ORGANIZATION':'true', **changes})

    def test_shared_runtime_policy_requires_matching_scope(self):
        config = {**configuration({**fixture(), 'RAZORPAY_DEMO_SHARED_ORGANIZATION':'true',
                  'RAZORPAY_DEMO_ORGANIZATION_ID':'1', 'STOREFRONT_ORGANIZATION_ID':'1'}),
                  **dict.fromkeys(REQUIRED_POLICIES, True), 'SETTINGS_MODULE':'config.settings',
                  'DEBUG':False, 'SESSION_COOKIE_SECURE':True, 'CSRF_COOKIE_SECURE':True,
                  'STOREFRONT_ORGANIZATION_ID':'1'}
        self.assertTrue(demo_mode_allowed(SimpleNamespace(**config)))
        for changes in (dict(RAZORPAY_DEMO_SHARED_ORGANIZATION=False),
                        dict(RAZORPAY_PRIMARY_ORGANIZATION_ID=2), dict(STOREFRONT_ORGANIZATION_ID='2'),
                        dict(STAFF_TOTP_REQUIRED=False)):
            self.assertFalse(demo_mode_allowed(SimpleNamespace(**{**config, **changes})))

    def test_worker_requires_explicit_non_render_environment(self):
        with self.assertRaises(RuntimeError):
            configuration(fixture(), worker=True)
        env = {**fixture(), 'RENDER':'', 'RAZORPAY_DEMO_WORKER_ENABLED':'true',
               'DATABASE_URL':'fixture', 'REDIS_URL':'fixture', 'AUDIT_INTEGRITY_KEY':'fixture'}
        self.assertTrue(configuration(env, worker=True)['RAZORPAY_DEMO_ENABLED'])

    def test_runtime_policy(self):
        config = {**configuration(fixture()), **dict.fromkeys(REQUIRED_POLICIES, True),
                  'SETTINGS_MODULE':'config.settings', 'DEBUG':False, 'SESSION_COOKIE_SECURE':True,
                  'CSRF_COOKIE_SECURE':True, 'STOREFRONT_ORGANIZATION_ID':'2'}
        self.assertTrue(demo_mode_allowed(SimpleNamespace(**config)))
        for key in ('DEBUG','STAFF_TOTP_REQUIRED','ACTION_STEP_UP_REQUIRED','ACTION_QUOTA_ENABLED','SECURE_SSL_REDIRECT',
                    'SESSION_COOKIE_SECURE','CSRF_COOKIE_SECURE','ORDER_FULFILLMENT_APPROVAL_REQUIRED','RETURN_APPROVAL_REQUIRED'):
            with self.subTest(key=key):
                self.assertFalse(demo_mode_allowed(SimpleNamespace(**{**config,key:not config[key]})))
        self.assertFalse(demo_mode_allowed(SimpleNamespace(**{**config,'SETTINGS_MODULE':'config.private_admin_settings'})))

    def test_all_customers_shared_academic_only(self):
        env = {**fixture(), 'RAZORPAY_DEMO_SHARED_ORGANIZATION':'true',
               'RAZORPAY_DEMO_ORGANIZATION_ID':'1', 'STOREFRONT_ORGANIZATION_ID':'1',
               'RAZORPAY_DEMO_ALL_CUSTOMERS':'true'}
        env.pop('RAZORPAY_DEMO_CUSTOMER_IDS')
        config = configuration(env)
        self.assertTrue(config['RAZORPAY_DEMO_ALL_CUSTOMERS'])
        self.assertFalse(config['RAZORPAY_DEMO_CUSTOMER_IDS'])
        self.assertTrue(config['RAZORPAY_DEMO_ACCEPT_NEW_ORDERS'])
        self.assertFalse(configuration({**env, 'RAZORPAY_DEMO_ACCEPT_NEW_ORDERS':'false'})['RAZORPAY_DEMO_ACCEPT_NEW_ORDERS'])
        for changes in (dict(RAZORPAY_DEMO_CUSTOMER_IDS='12'), dict(RAZORPAY_DEMO_ALL_CUSTOMERS='maybe'),
                        dict(RAZORPAY_DEMO_SHARED_ORGANIZATION='false', RAZORPAY_DEMO_ORGANIZATION_ID='2', STOREFRONT_ORGANIZATION_ID='2'),
                        dict(RAZORPAY_KEY_ID='rzp_live_fixture')):
            with self.subTest(fields=tuple(changes)), self.assertRaises(RuntimeError):
                configuration({**env, **changes})
        runtime = {**config, **dict.fromkeys(REQUIRED_POLICIES, True), 'SETTINGS_MODULE':'config.settings',
                   'DEBUG':False, 'SESSION_COOKIE_SECURE':True, 'CSRF_COOKIE_SECURE':True, 'STOREFRONT_ORGANIZATION_ID':'1'}
        self.assertTrue(demo_mode_allowed(SimpleNamespace(**runtime)))
        self.assertFalse(demo_mode_allowed(SimpleNamespace(**{**runtime, 'RAZORPAY_DEMO_CUSTOMER_IDS':{12}})))
