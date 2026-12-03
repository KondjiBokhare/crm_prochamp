"""Dedicated Render staging settings. Never use for the production database."""
import os
from .settings import *  # noqa: F403,F401
from .razorpay_staging import validate_environment
from cryptography.fernet import Fernet

validate_environment(os.environ)
try:
    Fernet(MFA_ENCRYPTION_KEY.encode())
except (ValueError, TypeError, AttributeError):
    raise RuntimeError('Razorpay staging: invalid MFA encryption key') from None

DEBUG = False
RAZORPAY_STAGING_ENABLED = True
ALLOWED_HOSTS = [os.environ['STAGING_API_HOST']]
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')
SECURE_SSL_REDIRECT = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SECURE_HSTS_SECONDS = 3600
SECURE_HSTS_INCLUDE_SUBDOMAINS = False
SECURE_HSTS_PRELOAD = False
ROOT_ADMIN_ENABLED = PLATFORM_ADMIN_ENABLED = BREAK_GLASS_ENABLED = False
ADMIN_GATEWAY_MODE = 'disabled'
STAFF_TOTP_REQUIRED = ACTION_STEP_UP_REQUIRED = CUSTOMER_EMAIL_OTP_REQUIRED = True

DATABASES = {'default': dj_database_url.parse(os.environ['STAGING_DATABASE_URL'], conn_max_age=60, ssl_require=True)}
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.redis.RedisCache',
                      'LOCATION': os.environ['STAGING_CACHE_REDIS_URL']}}
ACTION_QUOTA_REDIS_URL = os.environ['STAGING_QUOTA_REDIS_URL']
ACTION_QUOTA_REDIS_PROVIDER = 'redis'
ACTION_QUOTA_KEY_PREFIX = 'techgear:razorpay-staging:action-quota:v1'
ACTION_QUOTA_ENABLED = PLATFORM_LOGIN_LIMIT_ENABLED = True

# Only a separately configured HTTPS staging frontend is allowed. No localhost or
# production frontend origins inherited from the base module.
import re
_frontend = os.getenv('STAGING_FRONTEND_ORIGIN', '')
if _frontend and (not re.fullmatch(r'https://[a-z0-9][a-z0-9-]*\.onrender\.com', _frontend)
                  or _frontend == 'https://crm-prochamp-frontend.onrender.com'):
    raise RuntimeError('Razorpay staging: invalid dedicated frontend origin')
CORS_ALLOWED_ORIGINS = [_frontend] if _frontend else []
CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS.copy()
FRONTEND_BASE_URL = _frontend or ('https://' + ALLOWED_HOSTS[0])
# Staging must not send real email or print OTPs to service logs.
EMAIL_PROVIDER = 'smtp'
EMAIL_BACKEND = 'django.core.mail.backends.dummy.EmailBackend'
GOOGLE_APPS_SCRIPT_URL = GOOGLE_APPS_SCRIPT_SECRET = ''
CUSTOMER_NOTIFICATION_EMAIL_ENABLED = False
STAFF_INVITATION_URL = ORGANIZATION_INVITATION_URL = ''
MEDIA_ROOT = BASE_DIR / 'media' / 'razorpay-staging'

CATEGORY_CREATE_APPROVAL_REQUIRED = PRODUCT_CREATE_APPROVAL_REQUIRED = COUPON_APPROVAL_REQUIRED = True
SECURE_CHECKOUT_ENABLED = ORDER_FULFILLMENT_APPROVAL_REQUIRED = True
CHECKOUT_RESERVATION_TEST_MODE = False
SHIPMENT_APPROVAL_REQUIRED = DELIVERY_APPROVAL_REQUIRED = RETURN_APPROVAL_REQUIRED = REPLACEMENT_APPROVAL_REQUIRED = True
SUPPORT_APPROVAL_REQUIRED = CAMPAIGN_APPROVAL_REQUIRED = SEGMENT_APPROVAL_REQUIRED = LEAD_APPROVAL_REQUIRED = True
PROMOTION_APPROVAL_REQUIRED = REVIEW_APPROVAL_REQUIRED = True
RAZORPAY_TEST_ENABLED = RAZORPAY_WEBHOOK_ENABLED = RAZORPAY_REFUND_ENABLED = RETURN_REFUND_APPROVAL_REQUIRED = True
RAZORPAY_KEY_ID = os.environ['RAZORPAY_KEY_ID']
RAZORPAY_KEY_SECRET = os.environ['RAZORPAY_KEY_SECRET']
RAZORPAY_WEBHOOK_SECRET = os.environ['RAZORPAY_WEBHOOK_SECRET']
