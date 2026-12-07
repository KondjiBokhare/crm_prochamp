
"""
Django settings for config project.
"""

import os
from pathlib import Path

import dj_database_url
from dotenv import load_dotenv


# --------------------------------------------------
# Base configuration
# --------------------------------------------------

BASE_DIR = Path(__file__).resolve().parent.parent

load_dotenv(BASE_DIR / ".env")


def env_csv(name):
    """Read a comma-separated environment variable."""
    return [
        value.strip().rstrip("/")
        for value in os.getenv(name, "").split(",")
        if value.strip()
    ]


# --------------------------------------------------
# Security and environment
# --------------------------------------------------

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY")

if not SECRET_KEY:
    raise RuntimeError("DJANGO_SECRET_KEY must be configured")

JWT_SIGNING_KEY = os.getenv("JWT_SIGNING_KEY")
# Enable only after same-site HTTPS frontend/API deployment is verified.
BROWSER_REFRESH_COOKIE_ENABLED = os.getenv("BROWSER_REFRESH_COOKIE_ENABLED", "false").lower() in {"true", "1", "yes"}
BROWSER_REFRESH_COOKIE_SECURE = True
AUDIT_INTEGRITY_KEY = os.getenv("AUDIT_INTEGRITY_KEY", "")
STAFF_TOTP_REQUIRED = os.getenv("STAFF_TOTP_REQUIRED", "false").lower() in {"true", "1", "yes"}
CUSTOMER_EMAIL_OTP_REQUIRED = os.getenv("CUSTOMER_EMAIL_OTP_REQUIRED", "false").lower() in {"true", "1", "yes"}
CATEGORY_CREATE_APPROVAL_REQUIRED = os.getenv("CATEGORY_CREATE_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
PRODUCT_CREATE_APPROVAL_REQUIRED = os.getenv("PRODUCT_CREATE_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
COUPON_APPROVAL_REQUIRED = os.getenv("COUPON_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
ACTION_STEP_UP_REQUIRED = os.getenv("ACTION_STEP_UP_REQUIRED", "true" if STAFF_TOTP_REQUIRED else "false").lower() in {"true", "1", "yes"}
MFA_ENCRYPTION_KEY = os.getenv("MFA_ENCRYPTION_KEY", "")

DEBUG = os.getenv("DEBUG", "False").lower() in {
    "true",
    "1",
    "yes",
}

ALLOWED_HOSTS = [
    "localhost",
    "127.0.0.1",
    *env_csv("DJANGO_ALLOWED_HOSTS"),
]

render_hostname = os.getenv("RENDER_EXTERNAL_HOSTNAME")

if render_hostname:
    ALLOWED_HOSTS.append(render_hostname)

# Opt-in until the platform panel is deployed behind a private access gateway.
# Root web maintenance is disabled by default, including local development.
ROOT_ADMIN_ENABLED = os.getenv("ROOT_ADMIN_ENABLED", "false").lower() in {"true", "1", "yes"}
BREAK_GLASS_ENABLED = os.getenv("BREAK_GLASS_ENABLED", "false").lower() in {"true", "1", "yes"}
BREAK_GLASS_CODE_A_SHA256 = os.getenv("BREAK_GLASS_CODE_A_SHA256", "")
BREAK_GLASS_CODE_B_SHA256 = os.getenv("BREAK_GLASS_CODE_B_SHA256", "")
PLATFORM_ADMIN_ENABLED = os.getenv("PLATFORM_ADMIN_ENABLED", "false").lower() in {"true", "1", "yes"}
# Public deployments are closed by default. Loopback is reserved for the
# dedicated development/test settings, never an environment-selected mode.
ADMIN_GATEWAY_MODE = "private" if os.getenv("ADMIN_GATEWAY_MODE") == "private" else "disabled"
ADMIN_GATEWAY_HOST = os.getenv("ADMIN_GATEWAY_HOST", "").strip().lower()
ADMIN_GATEWAY_TRUSTED_PEERS = env_csv("ADMIN_GATEWAY_TRUSTED_PEERS")
ADMIN_GATEWAY_SECRET = os.getenv("ADMIN_GATEWAY_SECRET", "")
STAFF_INVITATION_URL = os.getenv("STAFF_INVITATION_URL", "")
ORGANIZATION_INVITATION_URL = os.getenv("ORGANIZATION_INVITATION_URL", "")

STOREFRONT_ORGANIZATION_ID = os.getenv(
    "STOREFRONT_ORGANIZATION_ID"
)

TURNSTILE_SECRET_KEY = os.getenv("TURNSTILE_SECRET_KEY")

FRONTEND_BASE_URL = os.getenv(
    "FRONTEND_BASE_URL", "http://localhost:5173"
).rstrip("/")


# --------------------------------------------------
# Applications
# --------------------------------------------------

INSTALLED_APPS = [
    "accounts.admin_config.RootAdminConfig",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "rest_framework",
    "corsheaders",
    "accounts",
    "crm.apps.CrmConfig",
]


# --------------------------------------------------
# Middleware
# --------------------------------------------------

MIDDLEWARE = [
    "config.response_security.ResponseSecurityMiddleware",
    "config.admin_gateway.PrivateAdminGatewayMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]


# --------------------------------------------------
# URLs and WSGI
# --------------------------------------------------

ROOT_URLCONF = "config.urls"

WSGI_APPLICATION = "config.wsgi.application"


# --------------------------------------------------
# Templates
# --------------------------------------------------

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]


# --------------------------------------------------
# Database
# --------------------------------------------------

DATABASE_URL = os.getenv("DATABASE_URL")

if DATABASE_URL:
    DATABASES = {
        "default": dj_database_url.parse(
            DATABASE_URL,
            conn_max_age=600,
            ssl_require=not DEBUG,
        )
    }
else:
    # Existing local and GitHub Actions configuration.
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": os.getenv("DB_NAME"),
            "USER": os.getenv("DB_USER"),
            "PASSWORD": os.getenv("DB_PASSWORD"),
            "HOST": os.getenv("DB_HOST"),
            "PORT": os.getenv("DB_PORT"),
        }
    }


# --------------------------------------------------
# Django REST Framework
# --------------------------------------------------

REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [
        "accounts.authentication.CustomJWTAuthentication",
    ],
    "DEFAULT_PERMISSION_CLASSES": [
        "rest_framework.permissions.IsAuthenticated",
    ],
    "EXCEPTION_HANDLER": "config.exceptions.custom_exception_handler",
    "DEFAULT_THROTTLE_CLASSES": [
        "rest_framework.throttling.AnonRateThrottle",
        "rest_framework.throttling.UserRateThrottle",
        "accounts.action_quotas.StaffActionQuotaThrottle",
    ],
    "DEFAULT_THROTTLE_RATES": {
        "anon": "120/minute",
        "user": "300/minute",
        "auth-login": "10/minute",
        "staff-invite": "25/hour",
        "auth-register": "5/minute",
        "auth-email-verify": "5/minute",
        "auth-password-reset-request": "5/minute",
        "auth-password-reset-confirm": "10/minute",
    },
}


# --------------------------------------------------
# Password validation
# --------------------------------------------------

PASSWORD_RESET_TIMEOUT = 15 * 60

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "UserAttributeSimilarityValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "MinimumLengthValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "CommonPasswordValidator"
        ),
    },
    {
        "NAME": (
            "django.contrib.auth.password_validation."
            "NumericPasswordValidator"
        ),
    },
]


# --------------------------------------------------
# Internationalization
# --------------------------------------------------

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True


# --------------------------------------------------
# Static files and WhiteNoise
# --------------------------------------------------

STATIC_URL = "/static/"

STATIC_ROOT = BASE_DIR / "staticfiles"

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": (
            "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}


# --------------------------------------------------
# Email
# --------------------------------------------------

EMAIL_HOST = os.getenv("EMAIL_HOST", "smtp.gmail.com")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = os.getenv("EMAIL_USE_TLS", "True").lower() in {
    "true",
    "1",
    "yes",
}
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")

# Switches to real Gmail SMTP delivery as soon as EMAIL_HOST_USER is
# configured; stays on the console backend (prints to the terminal)
# until then, so local dev keeps working without any credentials.
EMAIL_BACKEND = os.getenv(
    "EMAIL_BACKEND",
    "django.core.mail.backends.smtp.EmailBackend"
    if EMAIL_HOST_USER
    else "django.core.mail.backends.console.EmailBackend",
)

DEFAULT_FROM_EMAIL = os.getenv(
    "DEFAULT_FROM_EMAIL",
    EMAIL_HOST_USER or "noreply@example.com",
)

# Email provider selection
# Local development: existing Gmail SMTP
# Render production: Google Apps Script HTTPS relay

EMAIL_PROVIDER = os.getenv(
    "EMAIL_PROVIDER",
    "smtp",
).strip().lower()

GOOGLE_APPS_SCRIPT_URL = os.getenv(
    "GOOGLE_APPS_SCRIPT_URL",
    "",
).strip()

GOOGLE_APPS_SCRIPT_SECRET = os.getenv(
    "GOOGLE_APPS_SCRIPT_SECRET",
    "",
).strip()


# --------------------------------------------------
# Authentication user model
# --------------------------------------------------

AUTH_USER_MODEL = "accounts.User"


# --------------------------------------------------
# CORS and CSRF
# --------------------------------------------------

from corsheaders.defaults import default_headers
CORS_ALLOW_HEADERS = (*default_headers, "x-action-otp", "idempotency-key")
CORS_EXPOSE_HEADERS = ("Retry-After",)
CORS_ALLOW_CREDENTIALS = BROWSER_REFRESH_COOKIE_ENABLED

CORS_ALLOWED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    *env_csv("CORS_ALLOWED_ORIGINS"),
]

CSRF_TRUSTED_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    *env_csv("CSRF_TRUSTED_ORIGINS"),
]


# --------------------------------------------------
# Uploaded media
# --------------------------------------------------

MEDIA_ROOT = Path(
    os.getenv("MEDIA_ROOT", str(BASE_DIR / "media"))
)


# --------------------------------------------------
# Redis cache
# --------------------------------------------------

REDIS_URL = os.getenv(
    "REDIS_URL",
    "redis://127.0.0.1:6379/1",
)

CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
    }
}


# --------------------------------------------------
# Staff write quotas use a dedicated non-evicting Redis service.
# No automatic fallback to an evictable cache.
ACTION_QUOTA_ENABLED = True
ACTION_QUOTA_REDIS_URL = os.getenv("ACTION_QUOTA_REDIS_URL", "")
# Managed services require an explicit opt-in; never infer it from missing metadata.
ACTION_QUOTA_REDIS_PROVIDER = os.getenv("ACTION_QUOTA_REDIS_PROVIDER", "redis").strip().lower()
ACTION_QUOTA_KEY_PREFIX = "techgear:action-quota:v1"
ACTION_QUOTA_TOTAL_LIMIT = 25
ACTION_QUOTA_ACTION_LIMITS = {}
# Shared final-execution budget for high-impact approval operations, per staff actor.
CRITICAL_APPROVAL_HOURLY_LIMIT = 10
# Fixed server-side reserve for tenant security decisions, independent of business overrides.
EMERGENCY_ACTION_QUOTA_LIMIT = 25
# Separate combined budget for authenticated platform control-plane writes.
PLATFORM_ACTION_QUOTA_LIMIT = 25

# Independent pre-authentication limits; never tied to write-quota switches.
PLATFORM_LOGIN_LIMIT_ENABLED = True
PLATFORM_LOGIN_ACCOUNT_LIMIT = 8
PLATFORM_LOGIN_PEER_LIMIT = 30

# HTTPS configuration for Render
# --------------------------------------------------

if os.getenv("RENDER"):
    SECURE_PROXY_SSL_HEADER = (
        "HTTP_X_FORWARDED_PROTO",
        "https",
    )

    SESSION_COOKIE_SECURE = not DEBUG
    CSRF_COOKIE_SECURE = not DEBUG

if BROWSER_REFRESH_COOKIE_ENABLED:
    CSRF_COOKIE_SECURE = True
    CORS_ALLOWED_ORIGINS = env_csv("CORS_ALLOWED_ORIGINS")
    CSRF_TRUSTED_ORIGINS = env_csv("CSRF_TRUSTED_ORIGINS")

# Fail closed until the order lifecycle is explicitly enabled. No live online gateway yet.
SECURE_CHECKOUT_ENABLED = os.getenv("SECURE_CHECKOUT_ENABLED", "false").lower() in {"true", "1", "yes"}
ORDER_FULFILLMENT_APPROVAL_REQUIRED = os.getenv("ORDER_FULFILLMENT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
CHECKOUT_RESERVATION_TEST_MODE = False

# Online payments are disabled by default; dedicated staging or explicit demo opt-in only.
RAZORPAY_TEST_ENABLED = False
RAZORPAY_KEY_ID = ""
RAZORPAY_KEY_SECRET = ""

RAZORPAY_WEBHOOK_SECRET = ""
RAZORPAY_WEBHOOK_ENABLED = False

SHIPMENT_APPROVAL_REQUIRED = os.getenv("SHIPMENT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
DELIVERY_APPROVAL_REQUIRED = os.getenv("DELIVERY_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
RETURN_APPROVAL_REQUIRED = os.getenv("RETURN_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
REPLACEMENT_APPROVAL_REQUIRED = os.getenv("REPLACEMENT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}

RAZORPAY_REFUND_ENABLED = False
RETURN_REFUND_APPROVAL_REQUIRED = False
SUPPORT_APPROVAL_REQUIRED = os.getenv("SUPPORT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
CAMPAIGN_APPROVAL_REQUIRED = os.getenv("CAMPAIGN_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
SEGMENT_APPROVAL_REQUIRED = os.getenv("SEGMENT_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
LEAD_APPROVAL_REQUIRED = os.getenv("LEAD_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
# Storefront settings never allow direct publication, even if approval is disabled.
STOREFRONT_SETTINGS_APPROVAL_REQUIRED = True
COMMUNICATION_APPROVAL_REQUIRED = True
CUSTOMER_NOTIFICATION_EMAIL_ENABLED = os.getenv("CUSTOMER_NOTIFICATION_EMAIL_ENABLED", "false").lower() in {"true", "1", "yes"}
PROMOTION_APPROVAL_REQUIRED = os.getenv("PROMOTION_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}
REVIEW_APPROVAL_REQUIRED = os.getenv("REVIEW_APPROVAL_REQUIRED", "false").lower() in {"true", "1", "yes"}

# Default production behavior remains unchanged. Only this explicit Render demo
# opt-in loads gateway credentials; local/staging settings retain their own policy.
RAZORPAY_DEMO_ENABLED = False
if os.getenv('RENDER') == 'true' and os.getenv('RAZORPAY_DEMO_ENABLED') == 'true':
    from .razorpay_demo import configuration
    globals().update(configuration(os.environ))
