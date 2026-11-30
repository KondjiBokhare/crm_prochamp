"""Password-authenticated, short-lived TOTP login challenges. No tokens before MFA."""
import base64
import hashlib
import io
import secrets
from datetime import timedelta

import pyotp
import qrcode
from cryptography.fernet import Fernet, InvalidToken
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac
from rest_framework.response import Response

from .models import AuthSession, MfaLoginChallenge, TotpDevice, User


def mfa_required(user):
    if user.role == User.Role.PLATFORM_ADMIN:
        return False  # Separate Django-session panel, not protected by this flow.
    return (settings.STAFF_TOTP_REQUIRED and (user.is_superuser or user.role != User.Role.CUSTOMER)) or TotpDevice.objects.filter(user=user, confirmed_at__isnull=False).exists()


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_digest(user):
    return salted_hmac('techgear.mfa.password', user.password, algorithm='sha256').hexdigest()


def cipher():
    return Fernet(settings.MFA_ENCRYPTION_KEY.encode())


def reply(data, status=200):
    response = Response(data, status=status)
    response['Cache-Control'] = 'no-store'
    return response


def unavailable():
    return reply({'detail': 'Authenticator service unavailable.'}, 503)


def limited(device, now):
    return bool(device.failure_window_started and now < device.failure_window_started + timedelta(minutes=15) and device.failure_count >= 5)


@transaction.atomic
def start_login_challenge(user):
    # Lock the account to serialize challenge issuance and verification in PostgreSQL.
    locked = User.objects.select_for_update().get(pk=user.pk)
    if not locked.is_active or locked.password != user.password or locked.role == User.Role.PLATFORM_ADMIN:
        return reply({'detail': 'Sign in again.'}, 401)
    now = timezone.now()
    try:
        box = cipher()
        device = TotpDevice.objects.filter(user=locked).first()
        if device and limited(device, now):
            return reply({'detail': 'Too many verification attempts. Try again in 15 minutes.'}, 429)
        if not device:
            device = TotpDevice.objects.create(user=locked, encrypted_secret=box.encrypt(pyotp.random_base32().encode()).decode())
        enrollment = device.confirmed_at is None
        result = {'mfa_required': True, 'enrollment_required': enrollment, 'expires_in': 300}
        if enrollment:
            secret = box.decrypt(device.encrypted_secret.encode()).decode()
            uri = pyotp.TOTP(secret).provisioning_uri(name=locked.email, issuer_name='TechGear')
            image = qrcode.make(uri)
            buffer = io.BytesIO()
            image.save(buffer, format='PNG')
            result.update({'setup_key': secret, 'qr_code': 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()})
        raw = secrets.token_urlsafe(32)
        MfaLoginChallenge.objects.update_or_create(user=locked, defaults={'token_digest': digest(raw), 'password_digest': password_digest(locked), 'expires_at': now + timedelta(minutes=5)})
        result['challenge'] = raw
        return reply(result, 202)
    except (ValueError, InvalidToken):
        return unavailable()


@transaction.atomic
def complete_login_challenge(raw, code, request):
    if not isinstance(raw, str) or len(raw) > 128 or not raw:
        return reply({'detail': 'Invalid or expired challenge. Sign in again.'}, 401)
    token_digest = digest(raw)
    user_id = MfaLoginChallenge.objects.filter(token_digest=token_digest).values_list('user_id', flat=True).first()
    if not user_id:
        return reply({'detail': 'Invalid or expired challenge. Sign in again.'}, 401)
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if not user or not user.is_active or user.role == User.Role.PLATFORM_ADMIN:
        return reply({'detail': 'Invalid or expired challenge. Sign in again.'}, 401)
    challenge = MfaLoginChallenge.objects.filter(user=user, token_digest=token_digest).first()
    now = timezone.now()
    if not challenge or challenge.expires_at <= now or not constant_time_compare(challenge.password_digest, password_digest(user)):
        return reply({'detail': 'Invalid or expired challenge. Sign in again.'}, 401)
    device = TotpDevice.objects.filter(user=user).first()
    if not device:
        return reply({'detail': 'Invalid or expired challenge. Sign in again.'}, 401)
    if limited(device, now):
        return reply({'detail': 'Too many verification attempts. Try again in 15 minutes.'}, 429)
    try:
        totp = pyotp.TOTP(cipher().decrypt(device.encrypted_secret.encode()).decode())
    except (ValueError, InvalidToken):
        return unavailable()
    counter = int(now.timestamp()) // totp.interval
    # Accept ± one time step, but never accept a previously used counter.
    valid = None
    if isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit():
        for step in (counter, counter - 1, counter + 1):
            if step > device.last_counter and constant_time_compare(totp.generate_otp(step), code):
                valid = step
                break
    if valid is None:
        if not device.failure_window_started or now >= device.failure_window_started + timedelta(minutes=15):
            device.failure_window_started, device.failure_count = now, 0
        device.failure_count += 1
        device.save(update_fields=['failure_count', 'failure_window_started'])
        return reply({'detail': 'Invalid or previously used authenticator code.'}, 401)
    if device.confirmed_at is None:
        device.confirmed_at = now
        AuthSession.objects.filter(user=user, mfa_verified_at__isnull=True, revoked_at__isnull=True).update(revoked_at=now)
    device.last_counter, device.failure_count, device.failure_window_started = valid, 0, None
    device.save(update_fields=['confirmed_at', 'last_counter', 'failure_count', 'failure_window_started'])
    challenge.delete()
    from .views import build_auth_response, issue_session_tokens, record_successful_login
    access, refresh = issue_session_tokens(user, mfa_verified=True)
    record_successful_login(user, request)
    return reply(build_auth_response(user, access, refresh))
