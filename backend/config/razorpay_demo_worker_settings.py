"""Dedicated laptop reconciliation process; never use as a web application."""
import os
from .razorpay_demo import configuration

# Validate explicit environment before base settings can read a development .env.
_demo = configuration(os.environ, worker=True)
from .settings import *  # noqa: F403,E402

globals().update(_demo)
SESSION_COOKIE_SECURE = CSRF_COOKIE_SECURE = True
ROOT_ADMIN_ENABLED = PLATFORM_ADMIN_ENABLED = BREAK_GLASS_ENABLED = False
ADMIN_GATEWAY_MODE = 'disabled'
ROOT_URLCONF = 'config.razorpay_demo_worker_settings'
urlpatterns = []
EMAIL_PROVIDER = 'smtp'
EMAIL_BACKEND = 'django.core.mail.backends.dummy.EmailBackend'
CUSTOMER_NOTIFICATION_EMAIL_ENABLED = False
