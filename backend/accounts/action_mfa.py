"""Fresh, one-use TOTP proof for a specific authenticated write request.

Call after view permissions and before the business transaction. A valid code
is consumed even if the subsequent business operation fails. No reusable grant
or recovery-code bypass is issued. Share login's account lock and failure budget.
"""
import logging

import pyotp
from cryptography.fernet import InvalidToken
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from .mfa_service import cipher, failed_code, limited, reply, unavailable
from .models import AuthSession, TotpDevice, User

logger = logging.getLogger(__name__)


@transaction.atomic
def require_action_mfa(request, action, *, force=False):
    """Return None if allowed; otherwise a DRF response. Never log the code."""
    if not force and not settings.ACTION_STEP_UP_REQUIRED:
        return None
    actor = User.objects.select_for_update().filter(pk=request.user.pk, is_active=True).first()
    payload = request.auth if isinstance(request.auth, dict) else {}
    now = timezone.now()
    if not actor or actor.security_locked_at or actor.organization_id != request.user.organization_id or actor.role != request.user.role:
        return reply({'detail': 'Sign in again.', 'code': 'step_up_required'}, 403)
    session = AuthSession.objects.filter(pk=payload['sid'], user=actor, revoked_at__isnull=True,
        expires_at__gt=now, mfa_verified_at__isnull=False).first() if payload.get('sid') else None
    device = TotpDevice.objects.filter(user=actor, confirmed_at__isnull=False).first()
    if not session or not device:
        return reply({'detail': 'A verified authenticator session is required.', 'code': 'step_up_required'}, 403)
    if limited(device, now):
        return reply({'detail': 'Too many verification attempts. Try again later.', 'code': 'step_up_locked'}, 429)
    code = request.headers.get('X-Action-OTP', '')
    if not code:
        return reply({'detail': 'Enter a fresh authenticator code.', 'code': 'step_up_required'}, 403)
    try:
        totp = pyotp.TOTP(cipher().decrypt(device.encrypted_secret.encode()).decode())
    except (ValueError, InvalidToken):
        return unavailable()
    counter = int(now.timestamp()) // totp.interval
    valid = None
    if len(code) == 6 and code.isascii() and code.isdigit():
        for step in (counter, counter - 1, counter + 1):
            if step > device.last_counter and constant_time_compare(totp.generate_otp(step), code):
                valid = step
                break
    if valid is None:
        failed_code(device, now)
        from crm.security_alerts import record_staff_event
        record_staff_event(actor, 'ACTION_MFA_INVALID')
        logger.warning('Action MFA rejected user_id=%s action=%s', actor.pk, action)
        # 403 rather than 401: do not trigger the client's JWT refresh logic.
        return reply({'detail': 'Invalid or already used code. Wait for a new authenticator code.', 'code': 'step_up_invalid'}, 403)
    device.last_counter, device.failure_count, device.failure_window_started = valid, 0, None
    device.save(update_fields=['last_counter', 'failure_count', 'failure_window_started'])
    logger.info('Action MFA verified user_id=%s action=%s', actor.pk, action)
    return None
