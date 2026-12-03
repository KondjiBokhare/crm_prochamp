"""Password-authenticated, short-lived TOTP login challenges. No tokens before MFA."""
import base64
import hashlib
import io
import logging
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
from .mfa_enrollment import new_email_code, email_code_digest, deliver_enrollment_code
from .mfa_recovery import issue_recovery_codes


logger = logging.getLogger(__name__)


def mfa_required(user):
    if user.role in (User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER):
        return False  # Separate Django-session panel, not protected by this flow.
    if user.role == User.Role.CUSTOMER and not user.is_superuser:
        # Previously enrolled customers transition to email instead of TOTP.
        return settings.CUSTOMER_EMAIL_OTP_REQUIRED or TotpDevice.objects.filter(user=user, confirmed_at__isnull=False).exists()
    return user.security_recovery_approver or settings.STAFF_TOTP_REQUIRED or TotpDevice.objects.filter(user=user, confirmed_at__isnull=False).exists()


def session_mfa_valid(user, session):
    if not mfa_required(user):
        return True
    if user.role == User.Role.CUSTOMER:
        return bool(session.customer_email_verified_at)
    return bool(session.mfa_verified_at)


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


def password_digest(user):
    return salted_hmac('techgear.mfa.password', f'{user.email}:{user.password}', algorithm='sha256').hexdigest()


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


def enrollment_payload(user, device, box):
    secret = box.decrypt(device.encrypted_secret.encode()).decode()
    uri = pyotp.TOTP(secret).provisioning_uri(name=user.email, issuer_name='TechGear')
    image = qrcode.make(uri)
    buffer = io.BytesIO()
    image.save(buffer, format='PNG')
    return {'mfa_required': True, 'enrollment_required': True, 'expires_in': 300,
            'setup_key': secret, 'qr_code': 'data:image/png;base64,' + base64.b64encode(buffer.getvalue()).decode()}


def failed_code(device, now):
    if not device.failure_window_started or now >= device.failure_window_started + timedelta(minutes=15):
        device.failure_window_started, device.failure_count = now, 0
    device.failure_count += 1
    device.save(update_fields=['failure_count', 'failure_window_started'])
    return reply({'detail': 'Invalid or previously used verification code.'}, 401)


@transaction.atomic
def start_login_challenge(user):
    from .account_recovery import eligible as recovery_eligible
    # Lock the account to serialize challenge issuance and verification in PostgreSQL.
    locked = User.objects.select_for_update().get(pk=user.pk)
    if not locked.is_active or locked.security_locked_at or locked.password != user.password or (locked.is_superuser or locked.role in (User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER)):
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
        raw = secrets.token_urlsafe(32)
        token_digest = digest(raw)
        result = {'mfa_required': True, 'enrollment_required': False, 'expires_in': 300, 'challenge': raw, 'recovery_available': not enrollment and device.recovery_codes.filter(used_at__isnull=True).exists() and recovery_eligible(locked), 'assisted_recovery_available': not enrollment and recovery_eligible(locked)}
        from .recovery_reset import approved_recovery_available
        result['approved_recovery_available'] = not enrollment and approved_recovery_available(locked, now)
        email_digest = ''
        if enrollment:
            if device.enrollment_email_sent_at and now < device.enrollment_email_sent_at + timedelta(seconds=60):
                response = reply({'detail': 'Wait one minute before requesting another enrollment email.'}, 429)
                response['Retry-After'] = str(max(1, 60 - int((now - device.enrollment_email_sent_at).total_seconds())))
                return response
            code = new_email_code()
            email_digest = email_code_digest(locked, token_digest, code)
            device.enrollment_email_sent_at = now
            device.save(update_fields=['enrollment_email_sent_at'])
            result['email_verification_required'] = True
        MfaLoginChallenge.objects.update_or_create(user=locked, defaults={'token_digest': token_digest, 'password_digest': password_digest(locked), 'expires_at': now + timedelta(minutes=5), 'enrollment_email_digest': email_digest})
        if enrollment and not deliver_enrollment_code(locked, code):
            MfaLoginChallenge.objects.filter(user=locked, token_digest=token_digest).delete()
            return unavailable()
        return reply(result, 202)
    except (ValueError, InvalidToken):
        return unavailable()


@transaction.atomic
def start_locked_recovery_challenge(user):
    from .account_recovery import active_incident
    from .recovery_reset import approved_recovery_available
    locked = User.objects.select_for_update().get(pk=user.pk)
    if locked.password != user.password or not active_incident(locked):
        return reply({'detail': 'Locked-account recovery is unavailable. Contact your security administrator.'}, 403)
    device = TotpDevice.objects.filter(user=locked, confirmed_at__isnull=False).first()
    now = timezone.now()
    if not device:
        return reply({'detail': 'Contact your security administrator.'}, 403)
    if limited(device, now):
        return reply({'detail': 'Too many verification attempts. Try again later.'}, 429)
    raw = secrets.token_urlsafe(32)
    MfaLoginChallenge.objects.update_or_create(user=locked, defaults={'token_digest': digest(raw),
        'password_digest': password_digest(locked), 'expires_at': now + timedelta(minutes=5), 'enrollment_email_digest': ''})
    return reply({'mfa_required': True, 'locked_recovery_only': True, 'challenge': raw, 'expires_in': 300,
        'recovery_available': device.recovery_codes.filter(used_at__isnull=True).exists(),
        'assisted_recovery_available': True, 'approved_recovery_available': approved_recovery_available(locked, now)}, 202)


@transaction.atomic
def complete_login_challenge(raw, code, request, *, recovery=False, regenerate=False, assisted=False):
    if not isinstance(raw, str) or len(raw) > 128 or not raw:
        return reply({'detail': 'Invalid or expired challenge. Sign in again.'}, 401)
    token_digest = digest(raw)
    user_id = MfaLoginChallenge.objects.filter(token_digest=token_digest).values_list('user_id', flat=True).first()
    if not user_id:
        return reply({'detail': 'Invalid or expired challenge. Sign in again.'}, 401)
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if not user or not user.is_active or user.is_superuser or user.role in (User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER):
        return reply({'detail': 'Invalid or expired challenge. Sign in again.'}, 401)
    if user.security_locked_at and (not (recovery or assisted) or regenerate):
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
    if challenge.enrollment_email_digest:
        if recovery or regenerate or assisted:
            return failed_code(device, now)
        if device.confirmed_at is not None:
            return reply({'detail': 'Invalid or expired challenge. Sign in again.'}, 401)
        if not (isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit()
                and constant_time_compare(challenge.enrollment_email_digest, email_code_digest(user, token_digest, code))):
            return failed_code(device, now)
        try:
            box = cipher()
            # Rotate any prior unconfirmed seed; only this mailbox-proven challenge can see the new seed.
            device.encrypted_secret = box.encrypt(pyotp.random_base32().encode()).decode()
            result = enrollment_payload(user, device, box)
        except (ValueError, InvalidToken):
            return unavailable()
        device.save(update_fields=['encrypted_secret'])
        new_raw = secrets.token_urlsafe(32)
        challenge.token_digest = digest(new_raw)
        challenge.enrollment_email_digest = ''
        challenge.expires_at = now + timedelta(minutes=5)
        challenge.save(update_fields=['token_digest', 'enrollment_email_digest', 'expires_at'])
        result['challenge'] = new_raw
        return reply(result, 202)
    if recovery or assisted:
        if regenerate or (recovery and assisted):
            return failed_code(device, now)
        from .account_recovery import begin_recovery
        return begin_recovery(user, device, challenge, code, now, assisted=assisted)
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
        return failed_code(device, now)
    if device.confirmed_at is None:
        device.confirmed_at = now
        AuthSession.objects.filter(user=user, mfa_verified_at__isnull=True, revoked_at__isnull=True).update(revoked_at=now)
    device.last_counter, device.failure_count, device.failure_window_started = valid, 0, None
    device.save(update_fields=['confirmed_at', 'last_counter', 'failure_count', 'failure_window_started'])
    challenge.delete()
    from .views import build_auth_response, issue_session_tokens, record_successful_login
    access, refresh = issue_session_tokens(user, mfa_verified=True)
    record_successful_login(user, request)
    result = build_auth_response(user, access, refresh)
    if regenerate or not device.recovery_codes.exists():
        result['recovery_codes'] = issue_recovery_codes(device)
        logger.info('MFA recovery codes issued for user_id=%s', user.pk)
    return reply(result)
