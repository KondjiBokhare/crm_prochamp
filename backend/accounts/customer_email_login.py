"""Password-bound customer email OTP, independent of staff TOTP and recovery."""
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare, salted_hmac

from .email_utils import send_with_google_apps_script
from .mfa_service import digest, password_digest, reply, mfa_required
from .models import CustomerEmailLogin, User

logger = logging.getLogger(__name__)
WINDOW = timedelta(minutes=15)
LIFETIME = timedelta(minutes=5)
COOLDOWN = timedelta(seconds=60)
MAX_FAILURES = 5
MAX_SENDS = 5


def eligible(user):
    return bool(user and user.role == User.Role.CUSTOMER and user.is_active and not user.is_superuser and not user.security_locked_at)


def code_digest(user, token_digest, code):
    return salted_hmac('techgear.customer.login.email', f'{user.pk}:{user.email}:{token_digest}:{code}', algorithm='sha256').hexdigest()


def deliver_login_code(user, code):
    subject = 'TechGear sign-in verification'
    message = (f'Your TechGear sign-in code is: {code}\n\n'
               'It expires in five minutes. Never share this code. If you did not try to sign in, secure your account and contact TechGear support.')
    try:
        if settings.EMAIL_PROVIDER == 'apps_script':
            send_with_google_apps_script(user, subject, message)
            return True
        if settings.EMAIL_PROVIDER == 'smtp':
            return send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=False) == 1
    except Exception:
        logger.warning('Customer sign-in email delivery failed for user ID %s', user.pk)
    return False


def in_window(start, now):
    return start is not None and now < start + WINDOW


def retry(message, until, now):
    response = reply({'detail': message}, 429)
    response['Retry-After'] = str(max(1, int((until - now).total_seconds() + 0.999)))
    return response


def clear_challenge(state):
    state.token_digest = None
    state.code_digest = ''
    state.password_digest = ''
    state.expires_at = None
    state.save(update_fields=['token_digest', 'code_digest', 'password_digest', 'expires_at'])


@transaction.atomic
def start_customer_email_login(user):
    locked = User.objects.select_for_update().filter(pk=user.pk).first()
    if not eligible(locked) or locked.password != user.password or locked.email != user.email or not mfa_required(locked):
        return reply({'detail': 'Sign in again.'}, 401)
    now = timezone.now()
    state, _ = CustomerEmailLogin.objects.get_or_create(user=locked)
    if in_window(state.failure_window_started, now) and state.failure_count >= MAX_FAILURES:
        return retry('Too many verification attempts. Try again later.', state.failure_window_started + WINDOW, now)
    if state.sent_at and now < state.sent_at + COOLDOWN:
        return retry('Wait one minute before requesting another sign-in code.', state.sent_at + COOLDOWN, now)
    if in_window(state.send_window_started, now) and state.send_count >= MAX_SENDS:
        return retry('Too many sign-in codes requested. Try again later.', state.send_window_started + WINDOW, now)
    if not in_window(state.send_window_started, now):
        state.send_window_started, state.send_count = now, 0
    raw = secrets.token_urlsafe(32)
    code = f'{secrets.randbelow(1000000):06d}'
    state.token_digest = digest(raw)
    state.code_digest = code_digest(locked, state.token_digest, code)
    state.password_digest = password_digest(locked)
    state.expires_at = now + LIFETIME
    state.sent_at = now
    state.send_count += 1
    state.save()
    if not deliver_login_code(locked, code):
        clear_challenge(state)
        return reply({'detail': 'Sign-in email could not be sent. Try again later.'}, 503)
    return reply({'mfa_required': True, 'customer_email_otp': True, 'email_verification_required': True,
                  'challenge': raw, 'expires_in': 300, 'resend_after': 60}, 202)


def valid_raw(raw):
    return isinstance(raw, str) and 0 < len(raw) <= 128


def customer_challenge_exists(raw):
    return valid_raw(raw) and CustomerEmailLogin.objects.filter(token_digest=digest(raw)).exists()


@transaction.atomic
def verify_customer_email_login(request):
    raw, code = request.data.get('challenge'), request.data.get('code')
    invalid = lambda: reply({'detail': 'Invalid or expired sign-in code. Sign in again if it expired.'}, 401)
    if not valid_raw(raw):
        return invalid()
    token_digest = digest(raw)
    user_id = CustomerEmailLogin.objects.filter(token_digest=token_digest).values_list('user_id', flat=True).first()
    if not user_id:
        return invalid()
    user = User.objects.select_for_update().filter(pk=user_id).first()
    if not eligible(user) or not mfa_required(user):
        return invalid()
    state = CustomerEmailLogin.objects.filter(user=user, token_digest=token_digest).first()
    now = timezone.now()
    if not state or not state.expires_at or state.expires_at <= now or not constant_time_compare(state.password_digest, password_digest(user)):
        return invalid()
    if in_window(state.failure_window_started, now) and state.failure_count >= MAX_FAILURES:
        return retry('Too many verification attempts. Try again later.', state.failure_window_started + WINDOW, now)
    staff_flags = ('recovery', 'regenerate', 'assisted', 'recovery_email', 'replacement_start', 'replacement_email', 'replacement_totp')
    if any(request.data.get(flag) is True for flag in staff_flags) or not (
        isinstance(code, str) and len(code) == 6 and code.isascii() and code.isdigit()
        and constant_time_compare(state.code_digest, code_digest(user, token_digest, code))
    ):
        if not in_window(state.failure_window_started, now):
            state.failure_window_started, state.failure_count = now, 0
        state.failure_count += 1
        state.save(update_fields=['failure_count', 'failure_window_started'])
        return invalid()
    clear_challenge(state)
    state.failure_count, state.failure_window_started = 0, None
    state.save(update_fields=['failure_count', 'failure_window_started'])
    from .views import build_auth_response, issue_session_tokens, record_successful_login
    access, refresh = issue_session_tokens(user, customer_email_verified=True)
    record_successful_login(user, request)
    return reply(build_auth_response(user, access, refresh))
