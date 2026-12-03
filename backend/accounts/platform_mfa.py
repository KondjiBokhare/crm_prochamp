"""TOTP and revocable Django sessions for the isolated platform control plane."""
import logging
import uuid
from datetime import timedelta

import pyotp
from cryptography.fernet import InvalidToken
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from .mfa_service import cipher, failed_code, limited
from .models import AuthSession, TotpDevice, User

logger = logging.getLogger(__name__)
SESSION_KEY = 'platform_mfa_session'
SECURITY_SESSION_KEY = 'platform_security_mfa_session'
SESSION_SECONDS = 1800


@transaction.atomic
def verify_platform_totp(user, code, expected_role=User.Role.PLATFORM_ADMIN, *, action_session=None, console_root=False):
    """Consume a fresh TOTP and create a server-side proof; no JWT issued."""
    from .platform_admin import is_platform_identity
    from .admin_sites import is_root, root_identity
    actor = User.objects.select_for_update().filter(pk=user.pk).first()
    identity_ok = actor and ((root_identity(actor) if console_root else is_root(actor)) if expected_role is None else is_platform_identity(actor, expected_role))
    if not identity_ok or actor.password != user.password:
        return None
    now = timezone.now()
    if action_session is not None and not AuthSession.objects.filter(pk=action_session, user=actor,
            revoked_at__isnull=True, expires_at__gt=now, mfa_verified_at__isnull=False).exists():
        return None
    device = TotpDevice.objects.filter(user=actor, confirmed_at__isnull=False).first()
    if not device or limited(device, now):
        return None
    try:
        totp = pyotp.TOTP(cipher().decrypt(device.encrypted_secret.encode()).decode())
    except (ValueError, InvalidToken):
        logger.error('Platform authenticator unavailable user_id=%s', actor.pk)
        return None
    counter = int(now.timestamp()) // totp.interval
    valid = None
    if isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit():
        for step in (counter, counter - 1, counter + 1):
            if step > device.last_counter and constant_time_compare(totp.generate_otp(step), code):
                valid = step
                break
    if valid is None:
        failed_code(device, now)
        logger.warning('Platform MFA rejected user_id=%s', actor.pk)
        return None
    device.last_counter, device.failure_count, device.failure_window_started = valid, 0, None
    device.save(update_fields=['last_counter', 'failure_count', 'failure_window_started'])
    if action_session is not None:
        logger.info("Platform action MFA verified user_id=%s", actor.pk)
        return str(action_session)
    session = AuthSession.objects.create(user=actor, mfa_verified_at=now,
                                         expires_at=now + timedelta(seconds=600 if expected_role is None else SESSION_SECONDS))
    logger.info('Platform MFA verified user_id=%s', actor.pk)
    return str(session.pk)


def platform_session_id(request, session_key=SESSION_KEY):
    try:
        return uuid.UUID(str(request.session.get(session_key, '')))
    except (TypeError, ValueError):
        return None


def valid_platform_session(request, session_key=SESSION_KEY):
    sid = platform_session_id(request, session_key)
    return bool(sid and AuthSession.objects.filter(pk=sid, user=request.user,
                revoked_at__isnull=True, mfa_verified_at__isnull=False,
                expires_at__gt=timezone.now()).exists())


def revoke_platform_session(request, session_key=SESSION_KEY):
    sid = platform_session_id(request, session_key)
    if sid and request.user.is_authenticated:
        AuthSession.objects.filter(pk=sid, user=request.user, revoked_at__isnull=True).update(revoked_at=timezone.now())
    request.session.pop(session_key, None)
