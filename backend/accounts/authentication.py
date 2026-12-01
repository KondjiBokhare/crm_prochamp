
from django.contrib.auth import get_user_model
from rest_framework.authentication import (
    BaseAuthentication,
    get_authorization_header,
)
from rest_framework.exceptions import AuthenticationFailed

from django.utils import timezone
from .models import AuthSession
from .token_service import TokenError, decode_token


User = get_user_model()


class CustomJWTAuthentication(BaseAuthentication):
    """
    Authenticate API requests using our own JWT access tokens.
    """

    keyword = b"bearer"

    def authenticate(self, request):
        auth_header = get_authorization_header(request).split()

        # No Authorization header: allow other authentication
        # methods or permission classes to handle the request.
        if not auth_header:
            return None

        # Ignore credentials using a different authentication scheme.
        if auth_header[0].lower() != self.keyword:
            return None

        if len(auth_header) != 2:
            raise AuthenticationFailed(
                "Invalid Authorization header."
            )

        try:
            token = auth_header[1].decode("utf-8")
            payload = decode_token(
                token,
                expected_type="access",
            )
        except (UnicodeDecodeError, TokenError):
            raise AuthenticationFailed(
                "Invalid or expired access token."
            )

        try:
            user_id = payload["sub"]
            user = User.objects.get(pk=user_id)
        except (KeyError, TypeError, ValueError, User.DoesNotExist):
            raise AuthenticationFailed(
                "User associated with this token was not found."
            )

        if user.is_superuser or user.role in (User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER):
            raise AuthenticationFailed("Invalid or expired access token.")

        if not user.is_active or user.security_locked_at:
            raise AuthenticationFailed(
                "This account is inactive."
            )

        session = AuthSession.objects.filter(
            pk=payload["sid"], user=user, revoked_at__isnull=True,
            expires_at__gt=timezone.now(),
        ).first() if payload.get("sid") else None
        if session is None:
            raise AuthenticationFailed("Session expired or revoked. Please sign in again.")
        from .mfa_service import mfa_required
        if mfa_required(user) and not session.mfa_verified_at:
            raise AuthenticationFailed("MFA sign-in required.")

        return (user, payload)

    def authenticate_header(self, request):
        return "Bearer"
