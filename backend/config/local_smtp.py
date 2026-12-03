"""Explicit SMTP configuration for isolated local PostgreSQL settings."""


def local_smtp_overrides(env):
    if env.get('LOCAL_SMTP_ENABLED', 'false').strip().lower() not in {'true', '1', 'yes'}:
        return {}
    user = env.get('LOCAL_SMTP_EMAIL', '').strip()
    password = env.get('LOCAL_SMTP_APP_PASSWORD', '').replace(' ', '').strip()
    if not user or '@' not in user or any(c.isspace() for c in user) or not password:
        raise RuntimeError('Local SMTP requires LOCAL_SMTP_EMAIL and LOCAL_SMTP_APP_PASSWORD.')
    return {
        'EMAIL_PROVIDER': 'smtp',
        'EMAIL_BACKEND': 'django.core.mail.backends.smtp.EmailBackend',
        'EMAIL_HOST': 'smtp.gmail.com',
        'EMAIL_PORT': 587,
        'EMAIL_USE_TLS': True,
        'EMAIL_USE_SSL': False,
        'EMAIL_HOST_USER': user,
        'EMAIL_HOST_PASSWORD': password,
        'DEFAULT_FROM_EMAIL': user,
        'EMAIL_TIMEOUT': 20,
    }
