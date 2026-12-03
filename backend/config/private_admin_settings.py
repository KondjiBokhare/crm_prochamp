"""Dedicated private control plane; never use for the public Render service."""
import os
import re

# Require explicit process environment, not development .env defaults.
_REQUIRED = (
    'DATABASE_URL', 'DJANGO_SECRET_KEY', 'JWT_SIGNING_KEY', 'MFA_ENCRYPTION_KEY',
    'AUDIT_INTEGRITY_KEY', 'REDIS_URL', 'ACTION_QUOTA_REDIS_URL',
    'ADMIN_GATEWAY_HOST', 'ADMIN_GATEWAY_SECRET', 'PRIVATE_ADMIN_ALLOWED_LOGINS',
    'ORGANIZATION_INVITATION_URL', 'STAFF_INVITATION_URL', 'FRONTEND_BASE_URL',
)
if any(not os.environ.get(key) for key in _REQUIRED):
    raise RuntimeError('Missing explicit private administrator environment configuration.')
if os.getenv('RENDER') or os.getenv('DEBUG', '').lower() != 'false':
    raise RuntimeError('Private administrator requires a dedicated non-Render production process.')
from .settings import *  # noqa: F403,E402

if not re.fullmatch(r'[a-z0-9-]+\.[a-z0-9-]+\.ts\.net', ADMIN_GATEWAY_HOST):
    raise RuntimeError('Expected a Tailscale machine hostname without trailing dot.')
if not re.fullmatch(r'[0-9a-f]{64}', ADMIN_GATEWAY_SECRET):
    raise RuntimeError('Invalid gateway secret.')
if not DATABASE_URL.startswith(('postgres://', 'postgresql://')):
    raise RuntimeError('Production PostgreSQL URL required.')
PRIVATE_ADMIN_ALLOWED_LOGINS = frozenset(x.strip().lower() for x in os.environ['PRIVATE_ADMIN_ALLOWED_LOGINS'].split(',') if x.strip())
if not PRIVATE_ADMIN_ALLOWED_LOGINS:
    raise RuntimeError('Explicit Tailscale login allowlist required.')
DEBUG = False
ALLOWED_HOSTS = [ADMIN_GATEWAY_HOST]
ADMIN_GATEWAY_MODE = 'private'
ADMIN_GATEWAY_TRUSTED_PEERS = ['127.0.0.1']
ROOT_ADMIN_ENABLED = False
BREAK_GLASS_ENABLED = False
PLATFORM_ADMIN_ENABLED = os.getenv('PRIVATE_ADMIN_ENABLE_PLATFORM') == 'true'
STAFF_TOTP_REQUIRED = True
ACTION_STEP_UP_REQUIRED = True
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_NAME = '__Host-techgear_private_session'
CSRF_COOKIE_NAME = '__Host-techgear_private_csrf'
SESSION_COOKIE_DOMAIN = None
CSRF_COOKIE_DOMAIN = None
SESSION_COOKIE_PATH = '/'
CSRF_COOKIE_PATH = '/'
CSRF_TRUSTED_ORIGINS = ['https://' + ADMIN_GATEWAY_HOST]
SECURE_PROXY_SSL_HEADER = None
USE_X_FORWARDED_HOST = False
SECURE_HSTS_SECONDS = 31536000
ROOT_URLCONF = 'config.private_admin_urls'
WSGI_APPLICATION = 'config.private_admin_wsgi.application'
