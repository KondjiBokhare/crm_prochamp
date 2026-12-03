"""Customer-only email password reset. Never a staff recovery or login endpoint."""
import hashlib
import logging
import re
from collections.abc import Mapping
from urllib.parse import urlencode

from django.conf import settings
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import PasswordResetTokenGenerator
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.mail import send_mail
from django.core.validators import validate_email
from django.db import transaction
from django.utils import timezone
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.permissions import AllowAny
from rest_framework.throttling import ScopedRateThrottle

from .email_utils import send_with_google_apps_script
from .mfa_service import reply
from .models import AuthSession, CustomerEmailLogin, MfaLoginChallenge, RefreshToken, User

logger = logging.getLogger(__name__)
GENERIC = 'If an eligible customer account exists, a password reset link will be sent. Check your inbox and spam folder. Staff should contact their administrator.'
INVALID = 'This password reset link is invalid or expired. Request a new link.'


class CustomerResetToken(PasswordResetTokenGenerator):
    key_salt = 'techgear.customer.password-reset.v1'

    def _make_hash_value(self, user, timestamp):
        return f'{super()._make_hash_value(user, timestamp)}:{user.role}:{user.is_staff}:{user.is_superuser}:{user.is_active}:{user.security_locked_at}'


tokens = CustomerResetToken()


def eligible(user):
    return bool(user and user.role == User.Role.CUSTOMER and user.is_active
                and not user.is_staff and not user.is_superuser and not user.security_locked_at
                and user.has_usable_password())


def deliver(user):
    # A fragment stays out of HTTP request paths and referrer headers. The SPA
    # sends the credential only in the explicit reset confirmation POST body.
    fragment = urlencode({'uid': user.pk, 'token': tokens.make_token(user)})
    link = f'{settings.FRONTEND_BASE_URL.rstrip("/")}/reset-password#{fragment}'
    subject = 'Reset your TechGear password'
    message = (f'Use this link to choose a new password:\n{link}\n\n'
               'The link expires in 15 minutes and can only be used once. '
               'If you did not request this, ignore this email. Never share this link.')
    if settings.EMAIL_PROVIDER == 'apps_script':
        send_with_google_apps_script(user, subject, message)
    elif settings.EMAIL_PROVIDER == 'smtp':
        if send_mail(subject, message, settings.DEFAULT_FROM_EMAIL, [user.email], fail_silently=False) != 1:
            raise RuntimeError('Email not accepted')
    else:
        raise RuntimeError('Unsupported email provider')


@api_view(['POST'])
@permission_classes([AllowAny])
@authentication_classes([])
@throttle_classes([ScopedRateThrottle])
def request_customer_password_reset(request):
    email = request.data.get('email') if isinstance(request.data, Mapping) else None
    if not isinstance(email, str) or len(email) > 254:
        return reply({'detail': 'Enter a valid email address.'}, 400)
    email = email.strip().lower()
    try:
        validate_email(email)
    except ValidationError:
        return reply({'detail': 'Enter a valid email address.'}, 400)
    # Use the same cooldown and response for existing and unknown addresses.
    # Never put email addresses in shared cache keys.
    key = 'customer-password-reset:' + hashlib.sha256(email.encode()).hexdigest()
    try:
        admitted = cache.add(key, 1, timeout=60)
    except Exception:
        logger.warning('Customer password reset cooldown unavailable')
        return reply({'detail': 'Password reset is temporarily unavailable. Try again later.'}, 503)
    if admitted:
        matches = list(User.objects.filter(email__iexact=email)[:2])
        if len(matches) == 1 and eligible(matches[0]):
            try:
                deliver(matches[0])
            except Exception:
                # Do not expose delivery status, tokens or provider credentials.
                logger.warning('Customer password reset delivery failed for user ID %s', matches[0].pk)
    return reply({'detail': GENERIC}, 202)


request_customer_password_reset.cls.throttle_scope = 'auth-password-reset-request'


@api_view(['POST'])
@permission_classes([AllowAny])
@authentication_classes([])
@throttle_classes([ScopedRateThrottle])
@transaction.atomic
def confirm_customer_password_reset(request):
    data = request.data if isinstance(request.data, Mapping) else {}
    uid, token, password = (data.get(key) for key in ('uid', 'token', 'password'))
    if not (isinstance(uid, str) and re.fullmatch(r'[1-9][0-9]{0,18}', uid)
            and int(uid) <= 2**63-1 and isinstance(token, str) and 0 < len(token) <= 128):
        return reply({'detail': INVALID}, 400)
    user = User.objects.select_for_update().filter(pk=int(uid)).first()
    if not eligible(user) or not tokens.check_token(user, token):
        return reply({'detail': INVALID}, 400)
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        return reply({'detail': 'Choose a password between 12 and 128 characters.'}, 400)
    try:
        validate_password(password, user=user)
    except ValidationError as exc:
        return reply({'detail': ' '.join(exc.messages)}, 400)
    # Lock + password-bound token make redemption single-use, including concurrent
    # confirmations. Do not change role, activation, email, security lock or MFA policy.
    user.set_password(password)
    user.save(update_fields=['password'])
    now = timezone.now()
    AuthSession.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=now)
    RefreshToken.objects.filter(user=user, revoked_at__isnull=True).update(revoked_at=now)
    MfaLoginChallenge.objects.filter(user=user).delete()
    CustomerEmailLogin.objects.filter(user=user).update(token_digest=None, code_digest='', password_digest='', expires_at=None)
    transaction.on_commit(lambda: logger.info('Customer password reset completed for user ID %s', user.pk))
    return reply({'detail': 'Password updated. Sign in again with your new password.'})


confirm_customer_password_reset.cls.throttle_scope = 'auth-password-reset-confirm'
