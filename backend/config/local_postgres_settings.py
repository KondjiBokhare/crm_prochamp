"""Isolated Docker PostgreSQL development settings; never use in production.

Intentionally does not accept DATABASE_URL or a configurable database host.
The old SQLite database and its local settings are left untouched.
"""
import os
import base64
import hashlib
from .local_settings import *  # noqa: F403,F401

_password = os.getenv('TECHGEAR_LOCAL_PG_PASSWORD')
if not _password:
    raise RuntimeError('Set TECHGEAR_LOCAL_PG_PASSWORD in this terminal first.')

DATABASES = {'default': {
    'ENGINE': 'django.db.backends.postgresql',
    'HOST': '127.0.0.1',
    'PORT': '55432',
    'NAME': 'techgear_local',
    'USER': 'techgear_local',
    'PASSWORD': _password,
    'CONN_MAX_AGE': 0,
    'OPTIONS': {'sslmode': 'disable', 'connect_timeout': 5},
    'TEST': {'NAME': 'techgear_local_test'},
}}
# Separate dev-only signing/encryption domains, so SQLite tokens and pending
# enrollment secrets cannot be reused with a fresh PostgreSQL identity.
SECRET_KEY = 'local-postgres-only-not-a-production-secret-v1'
AUDIT_INTEGRITY_KEY = os.getenv("LOCAL_POSTGRES_AUDIT_INTEGRITY_KEY", "")
JWT_SIGNING_KEY = 'local-postgres-only-jwt-signing-key-not-production-v1'
MFA_ENCRYPTION_KEY = base64.urlsafe_b64encode(
    hashlib.sha256(b'techgear-local-postgres-totp-only').digest()
).decode()
EMAIL_FILE_PATH = BASE_DIR / 'local_mail_postgres'  # noqa: F405
# Explicit local-only SMTP opt-in; never reuse production credentials implicitly.
from .local_smtp import local_smtp_overrides  # noqa: E402

globals().update(local_smtp_overrides(os.environ))
MEDIA_ROOT = BASE_DIR / 'media' / 'local-postgres'  # noqa: F405
ACTION_QUOTA_REDIS_URL = 'redis://127.0.0.1:6380/0'
ACTION_QUOTA_KEY_PREFIX = 'techgear:local-postgres:action-quota:v1'
CATEGORY_CREATE_APPROVAL_REQUIRED = True
# Enable the backend-only product pilot explicitly until the UI is integrated.
PRODUCT_CREATE_APPROVAL_REQUIRED = os.getenv("LOCAL_PRODUCT_CREATE_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
COUPON_APPROVAL_REQUIRED = os.getenv("LOCAL_COUPON_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}

ORDER_FULFILLMENT_APPROVAL_REQUIRED = os.getenv("LOCAL_ORDER_FULFILLMENT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
SECURE_CHECKOUT_ENABLED = os.getenv("LOCAL_SECURE_CHECKOUT_ENABLED", "false").lower() in {"true", "1", "yes"}
CHECKOUT_RESERVATION_TEST_MODE = os.getenv("LOCAL_CHECKOUT_RESERVATION_TEST_MODE", "false").lower() in {"true", "1", "yes"}

RAZORPAY_TEST_ENABLED = os.getenv("LOCAL_RAZORPAY_TEST_ENABLED", "false").lower() in {"true", "1", "yes"}
RAZORPAY_KEY_ID = os.getenv("RAZORPAY_KEY_ID", "")
RAZORPAY_KEY_SECRET = os.getenv("RAZORPAY_KEY_SECRET", "")

RAZORPAY_WEBHOOK_SECRET = os.getenv("RAZORPAY_WEBHOOK_SECRET", "")
RAZORPAY_WEBHOOK_ENABLED = os.getenv("LOCAL_RAZORPAY_WEBHOOK_ENABLED", "false").lower() in {"true", "1", "yes"}

SHIPMENT_APPROVAL_REQUIRED = os.getenv("LOCAL_SHIPMENT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
DELIVERY_APPROVAL_REQUIRED = os.getenv("LOCAL_DELIVERY_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
RETURN_APPROVAL_REQUIRED = os.getenv("LOCAL_RETURN_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
REPLACEMENT_APPROVAL_REQUIRED = os.getenv("LOCAL_REPLACEMENT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}

RAZORPAY_REFUND_ENABLED = os.getenv("LOCAL_RAZORPAY_REFUND_ENABLED", "false").lower() in {"true", "1", "yes"}
RETURN_REFUND_APPROVAL_REQUIRED = os.getenv("LOCAL_RETURN_REFUND_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}

SUPPORT_APPROVAL_REQUIRED = os.getenv("LOCAL_SUPPORT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
LEAD_APPROVAL_REQUIRED = os.getenv("LOCAL_LEAD_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
SEGMENT_APPROVAL_REQUIRED = os.getenv("LOCAL_SEGMENT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
CAMPAIGN_APPROVAL_REQUIRED = os.getenv("LOCAL_CAMPAIGN_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
PROMOTION_APPROVAL_REQUIRED = os.getenv("LOCAL_PROMOTION_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
REVIEW_APPROVAL_REQUIRED = os.getenv("LOCAL_REVIEW_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
