"""Isolated local development/test settings. Never deploy this settings module."""
import os

if os.getenv("RENDER") or os.getenv("RENDER_EXTERNAL_HOSTNAME"):
    raise RuntimeError("Phase 1 local settings must not be used on Render.")

# Base settings require a key even for an isolated test database.
os.environ.setdefault("DJANGO_SECRET_KEY", "local-phase1-only-not-a-production-secret")
from .settings import *  # noqa: F403,E402

DEBUG = True
SECRET_KEY = "local-phase1-only-not-a-production-secret"
JWT_SIGNING_KEY = "local-phase1-only-jwt-signing-key-1234567890"
ALLOWED_HOSTS = ["localhost", "127.0.0.1", "testserver"]
DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": BASE_DIR / "phase1-local.sqlite3"}}
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
STORAGES = {**STORAGES, "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}}
EMAIL_PROVIDER = "smtp"
EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
PLATFORM_ADMIN_ENABLED = True
STOREFRONT_ORGANIZATION_ID = None
MEDIA_ROOT = BASE_DIR / "media" / "phase1-local"
SESSION_COOKIE_SECURE = False
CSRF_COOKIE_SECURE = False
SECURE_SSL_REDIRECT = False
