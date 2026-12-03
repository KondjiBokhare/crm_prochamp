"""Use the configured CI database, with loopback control-plane test access."""
import sys

from .settings import *  # noqa: F401,F403

if len(sys.argv) < 2 or sys.argv[1] != 'test':
    raise RuntimeError('CI test settings may only run the Django test command.')

ADMIN_GATEWAY_MODE = 'loopback'
CUSTOMER_EMAIL_OTP_REQUIRED = False
ALLOWED_HOSTS = [*ALLOWED_HOSTS, 'testserver']

# Ephemeral encryption key used only by the test process.
from cryptography.fernet import Fernet
MFA_ENCRYPTION_KEY = Fernet.generate_key().decode()
