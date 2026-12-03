"""Fail-closed, test-only staging configuration checks; no network calls."""
import re
from urllib.parse import urlsplit

STAGING_MODULE = 'config.razorpay_staging_settings'


def staging_mode_allowed(settings):
    return bool(not settings.DEBUG
                and getattr(settings, 'SETTINGS_MODULE', '') == STAGING_MODULE
                and getattr(settings, 'RAZORPAY_STAGING_ENABLED', False)
                and settings.STAFF_TOTP_REQUIRED and settings.ACTION_STEP_UP_REQUIRED
                and settings.SESSION_COOKIE_SECURE and settings.CSRF_COOKIE_SECURE
                and settings.SECURE_SSL_REDIRECT)


def validate_environment(env):
    """Return only fixed field names on failure, never secret values."""
    def require(condition, message):
        if not condition:
            raise RuntimeError('Razorpay staging: ' + message)

    require(env.get('RAZORPAY_STAGING_ENABLED') == 'true', 'explicit opt-in required')
    require(env.get('DEBUG', '').lower() in ('false', '0', 'no'), 'DEBUG=False required')
    require(env.get('RENDER') == 'true', 'Render environment required')
    host = env.get('STAGING_API_HOST', '')
    require(re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.onrender\.com', host)
            and host != 'crm-prochamp-api.onrender.com', 'separate staging API hostname required')
    require(env.get('RENDER_SERVICE_TYPE') in ('web', 'worker'), 'dedicated web or worker service required')
    if env.get('RENDER_SERVICE_TYPE') == 'web':
        require(env.get('RENDER_EXTERNAL_HOSTNAME') == host, 'staging web hostname mismatch')
    for key, schemes in [('STAGING_DATABASE_URL', ('postgres', 'postgresql')),
                         ('STAGING_CACHE_REDIS_URL', ('redis', 'rediss')),
                         ('STAGING_QUOTA_REDIS_URL', ('redis', 'rediss'))]:
        try:
            parsed = urlsplit(env.get(key, ''))
            valid = parsed.scheme in schemes and bool(parsed.hostname) and parsed.hostname not in ('localhost', '127.0.0.1')
        except ValueError:
            valid = False
        require(valid, key + ' must identify a dedicated staging service')
    for staging, default in [('STAGING_DATABASE_URL', 'DATABASE_URL'),
                             ('STAGING_CACHE_REDIS_URL', 'REDIS_URL'),
                             ('STAGING_QUOTA_REDIS_URL', 'ACTION_QUOTA_REDIS_URL')]:
        require(not env.get(default) or env[staging] != env[default], staging + ' must not reuse the default service')
    require(env['STAGING_CACHE_REDIS_URL'] != env['STAGING_QUOTA_REDIS_URL'], 'separate quota Redis required')
    require(re.fullmatch(r'rzp_test_[A-Za-z0-9]+', env.get('RAZORPAY_KEY_ID', '')), 'test key ID required')
    secret = env.get('RAZORPAY_KEY_SECRET', '')
    webhook = env.get('RAZORPAY_WEBHOOK_SECRET', '')
    require(bool(secret) and len(webhook) >= 32 and secret != webhook, 'distinct API and webhook secrets required')
    django_key, jwt_key = env.get('DJANGO_SECRET_KEY', ''), env.get('JWT_SIGNING_KEY', '')
    require(len(django_key) >= 50 and len(jwt_key) >= 32 and django_key != jwt_key, 'distinct strong Django and JWT keys required')
    require(not django_key.startswith('local-') and not jwt_key.startswith('local-'), 'development signing keys forbidden')
    require(env.get('MFA_ENCRYPTION_KEY'), 'MFA encryption key required')
    require(env.get('STOREFRONT_ORGANIZATION_ID', '').isdigit() and int(env['STOREFRONT_ORGANIZATION_ID']) > 0,
            'staging organization ID required')
