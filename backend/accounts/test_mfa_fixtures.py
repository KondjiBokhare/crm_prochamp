"""Test-only authenticated admin writes with genuine one-use TOTP validation."""
from datetime import datetime, timezone as utc_timezone
from types import SimpleNamespace
from unittest.mock import patch

import pyotp
from django.core.cache import cache
from django.utils import timezone

from .mfa_service import cipher
from .models import TotpDevice
from .views import issue_session_tokens


class VerifiedAdminWrites:
    def authenticate_admin(self):
        cache.clear()
        self._admin_totp = pyotp.TOTP(pyotp.random_base32())
        TotpDevice.objects.create(
            user=self.admin,
            encrypted_secret=cipher().encrypt(self._admin_totp.secret.encode()).decode(),
            confirmed_at=timezone.now(),
        )
        access, _ = issue_session_tokens(self.admin, mfa_verified=True)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + access)

    def admin_write(self, method, url, body):
        # Advance only the action-MFA clock when consecutive writes need a new
        # counter. No sleeping, counter reset, mocked verifier or MFA bypass.
        last = TotpDevice.objects.get(user=self.admin).last_counter
        now = timezone.now()
        interval = self._admin_totp.interval
        counter = max(int(now.timestamp()) // interval, last + 1)
        instant = datetime.fromtimestamp(counter * interval + 1, tz=utc_timezone.utc)
        code = self._admin_totp.generate_otp(counter)
        with patch('accounts.action_mfa.timezone', SimpleNamespace(now=lambda: instant)):
            return getattr(self.client, method)(url, body, format='json', HTTP_X_ACTION_OTP=code)
