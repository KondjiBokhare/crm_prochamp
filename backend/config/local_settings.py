"""Isolated local development/test settings. Never deploy this settings module."""
import os

if os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_HOSTNAME"):
    raise RuntimeError("Local development settings must not be used on Render.")

# Base settings require a key even for an isolated test database.
os.environ.setdefault("DJANGO_SECRET_KEY", "local-phase1-only-not-a-production-secret")
from .settings import *  # noqa: F403,E402

DEBUG = True
SECRET_KEY = "local-phase1-only-not-a-production-secret"
AUDIT_INTEGRITY_KEY = os.getenv("LOCAL_AUDIT_INTEGRITY_KEY", "")
JWT_SIGNING_KEY = "local-phase1-only-jwt-signing-key-1234567890"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]
# Retain the existing local database file so previously created accounts survive.
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "phase1-local.sqlite3"}}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
STORAGES = {**STORAGES, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}
EMAIL_PROVIDER = "smtp"
EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
EMAIL_FILE_PATH = BASE_DIR / "local_mail"
# Never inherit a production frontend URL for local registration mail.
FRONTEND_BASE_URL = "http://localhost:5173"
ORGANIZATION_INVITATION_URL = "http://127.0.0.1:8000/organization-admin/activate/"
STAFF_INVITATION_URL = "http://127.0.0.1:8000/staff/activate/"
PLATFORM_ADMIN_ENABLED = True
ADMIN_GATEWAY_MODE = "loopback"
STOREFRONT_ORGANIZATION_ID = os.getenv("LOCAL_STOREFRONT_ORGANIZATION_ID") or None
MEDIA_ROOT = BASE_DIR / "media" / "phase1-local"
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
BROWSER_REFRESH_COOKIE_ENABLED = os.getenv("LOCAL_BROWSER_REFRESH_COOKIE_ENABLED", "false").lower() in {"true", "1", "yes"}
BROWSER_REFRESH_COOKIE_SECURE = False
CORS_ALLOW_CREDENTIALS = BROWSER_REFRESH_COOKIE_ENABLED
if BROWSER_REFRESH_COOKIE_ENABLED:
    CORS_ALLOWED_ORIGINS = ["http://127.0.0.1:5173"]
    CSRF_TRUSTED_ORIGINS = CORS_ALLOWED_ORIGINS.copy()
SECURE_SSL_REDIRECT = False

# Separate local quota store; never inherit a remote production URL.
ACTION_QUOTA_REDIS_URL = os.getenv("LOCAL_ACTION_QUOTA_REDIS_URL", "redis://127.0.0.1:6380/0")
ACTION_QUOTA_KEY_PREFIX = "techgear:local:action-quota:v1"
ACTION_QUOTA_REDIS_PROVIDER = "redis"

# Local-only deterministic encryption key; never use it in production.
import base64
import hashlib
MFA_ENCRYPTION_KEY = base64.urlsafe_b64encode(hashlib.sha256(b"techgear-local-totp-only").digest()).decode()
STAFF_TOTP_REQUIRED = True
CUSTOMER_EMAIL_OTP_REQUIRED = True
# Enable only for backend approval pilot until the CRM approval UI is integrated.
CATEGORY_CREATE_APPROVAL_REQUIRED = os.getenv("LOCAL_CATEGORY_CREATE_APPROVAL_REQUIRED", "true").lower() in {"true", "1", "yes"}

ACTION_STEP_UP_REQUIRED = True
