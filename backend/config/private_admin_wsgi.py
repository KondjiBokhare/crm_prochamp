import os
os.environ['DJANGO_SETTINGS_MODULE'] = 'config.private_admin_settings'
from django.core.wsgi import get_wsgi_application
from django.conf import settings
from .private_admin_boundary import wrap

application = wrap(get_wsgi_application(), settings.ADMIN_GATEWAY_HOST,
                   settings.ADMIN_GATEWAY_SECRET, settings.PRIVATE_ADMIN_ALLOWED_LOGINS,
                   settings.PRIVATE_ADMIN_ROLE_LOGINS, settings.ROOT_MAINTENANCE_WINDOW,
                   approved_devices=settings.PRIVATE_ADMIN_APPROVED_DEVICES,
                   developer_login=settings.PRIVATE_ADMIN_DEVELOPER_LOGIN)
