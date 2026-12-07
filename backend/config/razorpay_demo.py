"""Opt-in, test-only payment policy for an explicitly designated academic demo storefront."""
import re

WEB_MODULE = 'config.settings'
WORKER_MODULE = 'config.razorpay_demo_worker_settings'
REQUIRED_POLICIES = (
    'STAFF_TOTP_REQUIRED', 'ACTION_STEP_UP_REQUIRED', 'ACTION_QUOTA_ENABLED',
    'PRODUCT_CREATE_APPROVAL_REQUIRED', 'COUPON_APPROVAL_REQUIRED',
    'SECURE_CHECKOUT_ENABLED', 'ORDER_FULFILLMENT_APPROVAL_REQUIRED',
    'SHIPMENT_APPROVAL_REQUIRED', 'DELIVERY_APPROVAL_REQUIRED', 'RETURN_APPROVAL_REQUIRED',
)


def positive_id(value):
    if not re.fullmatch(r'[1-9][0-9]{0,18}', str(value)) or int(value) > 2**63-1:
        raise RuntimeError('Razorpay demo: invalid organization or customer ID')
    return int(value)


def configuration(env, *, worker=False):
    def require(condition, message):
        if not condition:
            raise RuntimeError('Razorpay demo: ' + message)

    require(env.get('RAZORPAY_DEMO_ENABLED') == 'true', 'explicit opt-in required')
    require(env.get('DEBUG', '').lower() in ('false', '0', 'no'), 'DEBUG=False required')
    if worker:
        require(env.get('RAZORPAY_DEMO_WORKER_ENABLED') == 'true' and not env.get('RENDER'),
                'dedicated local worker opt-in required')
        require(bool(env.get('DATABASE_URL')) and bool(env.get('REDIS_URL')) and bool(env.get('AUDIT_INTEGRITY_KEY')),
                'explicit database, cache and audit configuration required')
    else:
        require(env.get('RENDER') == 'true' and env.get('RENDER_SERVICE_TYPE') == 'web'
                and env.get('RENDER_EXTERNAL_HOSTNAME') == 'crm-prochamp-api.onrender.com',
                'dedicated TechGear Render web service required')
    demo = positive_id(env.get('RAZORPAY_DEMO_ORGANIZATION_ID'))
    primary = positive_id(env.get('RAZORPAY_PRIMARY_ORGANIZATION_ID'))
    shared = env.get('RAZORPAY_DEMO_SHARED_ORGANIZATION', 'false')
    require(shared in ('true', 'false'), 'invalid shared-organization switch')
    require(positive_id(env.get('STOREFRONT_ORGANIZATION_ID')) == demo,
            'demo organization must match the configured storefront')
    require((demo == primary) == (shared == 'true'),
            'same-organization demo requires explicit shared-organization opt-in; separate mode requires distinct IDs')
    accept = env.get('RAZORPAY_DEMO_ACCEPT_NEW_ORDERS', 'false')
    require(accept in ('true', 'false'), 'invalid new-order switch')
    raw_buyers = env.get('RAZORPAY_DEMO_CUSTOMER_IDS', '').strip()
    buyers = frozenset(positive_id(x.strip()) for x in raw_buyers.split(',')) if raw_buyers else frozenset()
    all_customers = env.get('RAZORPAY_DEMO_ALL_CUSTOMERS', 'false')
    require(all_customers in ('true', 'false'), 'invalid all-customer switch')
    require(all_customers == 'false' or (shared == 'true' and not buyers),
            'all-customer mode requires shared academic organization and an empty buyer list')
    require(len(buyers) <= 20 and (accept == 'false' or bool(buyers) or all_customers == 'true'),
            'provide authorized demo customers or explicitly enable all-customer mode before opening checkout')
    key, secret, webhook = (env.get(name, '') for name in ('RAZORPAY_KEY_ID', 'RAZORPAY_KEY_SECRET', 'RAZORPAY_WEBHOOK_SECRET'))
    require(re.fullmatch(r'rzp_test_[A-Za-z0-9]+', key) and bool(secret) and len(webhook) >= 32 and webhook != secret,
            'test API credentials and distinct webhook secret required')
    return dict(RAZORPAY_DEMO_ENABLED=True, RAZORPAY_DEMO_ORGANIZATION_ID=demo,
                RAZORPAY_PRIMARY_ORGANIZATION_ID=primary, RAZORPAY_DEMO_CUSTOMER_IDS=buyers,
                RAZORPAY_DEMO_SHARED_ORGANIZATION=shared == 'true',
                RAZORPAY_DEMO_ALL_CUSTOMERS=all_customers == 'true',
                RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=accept == 'true',
                RAZORPAY_TEST_ENABLED=True, RAZORPAY_WEBHOOK_ENABLED=True, RAZORPAY_REFUND_ENABLED=True,
                RETURN_REFUND_APPROVAL_REQUIRED=True, RAZORPAY_KEY_ID=key, RAZORPAY_KEY_SECRET=secret,
                RAZORPAY_WEBHOOK_SECRET=webhook, SECURE_SSL_REDIRECT=True)


def demo_mode_allowed(settings):
    return bool(getattr(settings, 'RAZORPAY_DEMO_ENABLED', False)
                and getattr(settings, 'SETTINGS_MODULE', '') in (WEB_MODULE, WORKER_MODULE)
                and not settings.DEBUG and settings.SECURE_SSL_REDIRECT
                and settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE
                and all(getattr(settings, name, False) for name in REQUIRED_POLICIES)
                and (not getattr(settings, 'RAZORPAY_DEMO_ALL_CUSTOMERS', False)
                     or (getattr(settings, 'RAZORPAY_DEMO_SHARED_ORGANIZATION', False) is True
                         and not getattr(settings, 'RAZORPAY_DEMO_CUSTOMER_IDS', ())))
                and getattr(settings, 'RAZORPAY_DEMO_ORGANIZATION_ID', None)
                and str(settings.RAZORPAY_DEMO_ORGANIZATION_ID) == str(settings.STOREFRONT_ORGANIZATION_ID)
                and ((settings.RAZORPAY_DEMO_ORGANIZATION_ID == settings.RAZORPAY_PRIMARY_ORGANIZATION_ID)
                     == (getattr(settings, 'RAZORPAY_DEMO_SHARED_ORGANIZATION', False) is True)))
