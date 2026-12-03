import uuid
from datetime import datetime, timezone as datetime_timezone

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone

from django.core import signing
from django.core.exceptions import ValidationError as DjangoValidationError
from .approval_authorities import effective_authorities, validate_authorities, is_cross_department, ORDINARY_ROLES

from rest_framework import generics, status
from rest_framework.decorators import api_view, authentication_classes, permission_classes, throttle_classes
from rest_framework.exceptions import PermissionDenied, ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from .email_utils import read_email_verification_token, send_verification_email
from .models import Organization, RefreshToken, AuthSession
from .permissions import (
    ACCOUNT_ROLE_ACCESS,
    IsSuperAdmin,
    IsOrganizationAdminWithCRMPagePermission,
    IsSuperAdminOrOrganizationAdminWithCRMPagePermission,
)
from .serializers import (
    OrganizationSerializer,
    RegisterSerializer,
    StaffUserSerializer,
    UserSerializer,
)
from .browser_refresh import cookie_auth_endpoint, refresh_from_request
from .token_service import (
    TokenError,
    REFRESH_TOKEN_LIFETIME,
    create_access_token,
    create_refresh_token,
    decode_token,
)


User = get_user_model()


# ============================================================
# AUTHENTICATION HELPERS
# ============================================================

def build_user_payload(user):
    """Return public user information for authentication responses."""
    return {
        "id": user.pk,
        "email": user.email,
        "role": user.role,
        "is_super_admin": user.is_superuser,
        "effective_role": (
            "SUPER_ADMIN" if user.is_superuser else user.role
        ),
    }


def build_auth_response(user, access_token, refresh_token):
    """Build a consistent login or refresh response."""
    return {
        "access": access_token,
        "refresh": refresh_token,
        "user": build_user_payload(user),
    }


def persist_refresh_token(user, raw_token):
    """Persist a validated refresh token identifier and expiry."""
    payload = decode_token(
        raw_token,
        expected_type="refresh",
    )

    RefreshToken.objects.create(
        user=user,
        session_id=payload.get("sid"),
        jti=uuid.UUID(payload["jti"]),
        expires_at=datetime.fromtimestamp(
            payload["exp"],
            tz=datetime_timezone.utc,
        ),
    )

    return payload


def parse_refresh_token(raw_token):
    """Return the subject and JTI of a validated refresh token."""
    payload = decode_token(
        raw_token,
        expected_type="refresh",
    )

    if not payload.get("sid"):
        raise TokenError("Legacy session. Please sign in again.")
    return payload["sub"], uuid.UUID(payload["jti"]), uuid.UUID(payload["sid"])


@transaction.atomic
def issue_session_tokens(user, session=None, *, mfa_verified=False, customer_email_verified=False):
    """Create a persisted session, or rotate tokens inside a locked session."""
    if session is None:
        session = AuthSession.objects.create(user=user, expires_at=timezone.now() + REFRESH_TOKEN_LIFETIME, mfa_verified_at=timezone.now() if mfa_verified else None, customer_email_verified_at=timezone.now() if customer_email_verified else None)
    access = create_access_token(user, session)
    refresh = create_refresh_token(user, session)
    persist_refresh_token(user, refresh)
    return access, refresh


# ============================================================
# AUDIT LOGGING
# ============================================================

def record_successful_login(user, request):
    """Update login metadata and record an optional CRM audit event."""
    try:
        from crm.models import AuditLog

        organization = getattr(user, "organization", None)

        if user.role == User.Role.CUSTOMER:
            from crm.storefront_utils import ensure_storefront_customer

            directory_customer = ensure_storefront_customer(user)

            organization = (
                getattr(directory_customer, "organization", None)
                or organization
            )

        user.last_login = timezone.now()
        user.save(update_fields=["last_login"])

        if organization:
            AuditLog.objects.create(
                organization=organization,
                user=user,
                action=AuditLog.ActionType.LOGIN,
                entity_type="User",
                entity_id=str(user.pk),
                description="Successful sign-in to the account.",
                ip_address=request.META.get("REMOTE_ADDR"),
            )

    except Exception:
        # Optional audit logging must not prevent authentication.
        pass


def record_tenant_management_audit(
    request,
    organization,
    action,
    entity_type,
    entity_id,
    description,
):
    """Record organization-management or staff-permission changes."""
    from crm.models import AuditLog

    AuditLog.objects.create(
        organization=organization,
        user=request.user,
        action=action,
        entity_type=entity_type,
        entity_id=str(entity_id),
        description=description,
        ip_address=request.META.get("REMOTE_ADDR"),
    )


# ============================================================
# REGISTRATION AND CURRENT USER
# ============================================================

class RegisterView(generics.CreateAPIView):
    """Register a customer through the public endpoint."""

    serializer_class = RegisterSerializer
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "auth-register"


class MeView(generics.RetrieveAPIView):
    """Return the currently authenticated user's profile."""

    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return self.request.user


class RoleAccessView(APIView):
    """Return the access contract for the available account roles."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user

        return Response(
            {
                "current_role": user.role,
                "is_super_admin": user.is_superuser,
                "effective_role": (
                    "SUPER_ADMIN" if user.is_superuser else user.role
                ),
                "roles": ACCOUNT_ROLE_ACCESS,
            }
        )


# ============================================================
# ORGANIZATION MANAGEMENT
# ============================================================

class OrganizationCreateView(generics.ListCreateAPIView):
    """
    List and create organizations.

    Only Super Admins can access this endpoint.
    """

    serializer_class = OrganizationSerializer
    permission_classes = [IsAuthenticated, IsSuperAdmin]
    queryset = Organization.objects.all()

    def perform_create(self, serializer):
        organization = serializer.save()

        record_tenant_management_audit(
            self.request,
            organization,
            "CREATE",
            "Organization",
            organization.pk,
            f"Created organization '{organization.name}'.",
        )


# ============================================================
# STAFF LISTING AND CREATION
# ============================================================

class StaffUserListCreateView(generics.ListAPIView):
    """List staff; all routine account creation uses invitations."""
    serializer_class = StaffUserSerializer
    crm_page_permission = "userManagement"
    permission_classes = [IsAuthenticated, IsSuperAdminOrOrganizationAdminWithCRMPagePermission]
    queryset = User.objects.filter(is_superuser=False).exclude(role__in=[User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER]).order_by("email")

    def get_queryset(self):
        queryset = super().get_queryset()
        actor = self.request.user

        # Super Admin can see all non-customer staff accounts.
        if actor.is_superuser:
            return queryset

        # Organization Admin can only see their organization's staff.
        if (
            actor.role == User.Role.ADMIN
            and actor.organization_id is not None
        ):
            return queryset.filter(
                organization_id=actor.organization_id
            )

        return queryset.none()

# ============================================================
# STAFF DETAILS AND PERMISSION ASSIGNMENT
# ============================================================

class StaffUserDetailView(generics.RetrieveUpdateAPIView):
    """
    Retrieve staff accounts and update staff permissions.

    Super Admin:
        - Can view all non-superadmin staff accounts.
        - Cannot edit staff through this endpoint.
        - Creates staff through StaffUserListCreateView instead.

    Organization Admin:
        - Can view staff from their own organization.
        - Can change ordinary staff permissions and separately transfer departments.
        - Cannot change names, emails, passwords, active status, or organization.
        - Cannot change their own permissions.
        - Cannot access staff from another organization.

    Other roles:
        - Cannot access this endpoint.
    """

    serializer_class = StaffUserSerializer
    crm_page_permission = "userManagement"

    # Only GET and PATCH are supported for this endpoint.
    http_method_names = [
        "get",
        "patch",
        "head",
        "options",
    ]

    queryset = (
        User.objects
        .filter(is_superuser=False)
        .exclude(role__in=[User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER])
    )

    def get_permissions(self):
        # Staff records may be viewed by Super Admins and
        # authorized Organization Admins.
        if self.request.method in ("GET", "HEAD", "OPTIONS"):
            permission_classes = [
                IsAuthenticated,
                IsSuperAdminOrOrganizationAdminWithCRMPagePermission,
            ]

        # Only Organization Admins may submit permission updates.
        # perform_update further restricts the fields they can edit.
        else:
            permission_classes = [
                IsAuthenticated,
                IsOrganizationAdminWithCRMPagePermission,
            ]

        return [
            permission_class()
            for permission_class in permission_classes
        ]

    def get_queryset(self):
        queryset = super().get_queryset()
        actor = self.request.user

        # Super Admin can retrieve any non-superadmin staff record.
        if actor.is_superuser:
            return queryset

        # Organization Admin can retrieve records from their own org.
        if (
            actor.role == User.Role.ADMIN
            and actor.organization_id is not None
        ):
            scoped = queryset.filter(organization_id=actor.organization_id)
            if self.request.method == "PATCH":
                scoped = scoped.select_for_update()
            return scoped

        # Other users receive no records.
        return queryset.none()

    def update(self, request, *args, **kwargs):
        from .action_mfa import require_action_mfa
        if not isinstance(request.data, dict):
            raise ValidationError({'detail': 'Expected an object.'})
        role_change = 'role' in request.data
        # The transfer is intentionally a distinct write, not an implicit permission edit.
        if role_change:
            if 'organization' in request.data:
                raise PermissionDenied("Organization reassignment is forbidden.")
            if set(request.data) != {'role', 'expected_role', 'role_change_reason'}:
                raise ValidationError({'detail': 'Department transfer requires role, expected_role and role_change_reason only.'})
        forced = role_change or 'cross_department_confirmed' in request.data
        denied = require_action_mfa(request, "staff_department_change" if role_change else "staff_access_update", force=forced)
        if denied is not None:
            return denied
        with transaction.atomic():
            if role_change:
                # Same organization-first lock order as business approvals.
                Organization.objects.select_for_update().get(pk=request.user.organization_id)
            actor = User.objects.select_for_update().get(pk=request.user.pk)
            if (not actor.is_active or actor.security_locked_at or actor.role != User.Role.ADMIN
                    or actor.organization_id != request.user.organization_id or actor.is_superuser
                    or "userManagement" not in (actor.crm_permissions or [])):
                raise PermissionDenied("Administrative authority changed.")
            if forced:
                auth = request.auth if isinstance(request.auth, dict) else {}
                if not auth.get('sid') or not AuthSession.objects.filter(pk=auth['sid'], user=actor,
                        revoked_at__isnull=True, expires_at__gt=timezone.now(), mfa_verified_at__isnull=False).exists():
                    raise PermissionDenied('A live authenticator session is required.')
            return super().update(request, *args, **kwargs)

    def perform_update(self, serializer):
            actor = self.request.user

            if actor.is_superuser:
                raise PermissionDenied(
                    "Super Admin cannot update staff through this endpoint."
                )

            changed_fields = set(serializer.validated_data.keys())

            # Organization reassignment is explicitly forbidden.
            # Return 403 Forbidden for this operation.
            if "organization" in changed_fields:
                raise PermissionDenied(
                    "Organization Admins cannot change a user's organization."
                )

            # Organization Admins cannot modify their own account or peer admins.
            if serializer.instance.pk == actor.pk:
                raise ValidationError({'detail': 'You cannot change your own permissions.'})
            if serializer.instance.role == User.Role.ADMIN:
                raise PermissionDenied('Organization Admin accounts are managed through platform provisioning.')
            if 'role' in changed_fields:
                from .staff_department import change_department
                change_department(self.request, serializer.instance, serializer.validated_data)
                return

            allowed = {"crm_permissions", "approval_authorities", "action_quota_limit", "cross_department_confirmed"}
            if not changed_fields or not changed_fields <= allowed or changed_fields == {'cross_department_confirmed'}:
                raise ValidationError({
                    "detail": (
                        "Organization Admins can only update "
                        "staff CRM permissions and action quotas."
                    )
                })

            target = serializer.instance
            if target.role not in ORDINARY_ROLES or target.is_staff or target.is_superuser:
                raise PermissionDenied('Only ordinary staff access may be edited.')
            pages = serializer.validated_data.get("crm_permissions", target.crm_permissions)
            if "userManagement" in pages:
                raise ValidationError({"permissions": "Staff cannot be granted administrative access."})
            from .incident_investigation import access_snapshot
            from .models import StaffAccessChange
            previous_access = access_snapshot(target)
            previous_quota = target.action_quota_limit
            before = effective_authorities(target)
            grants = serializer.validated_data.get("approval_authorities", effective_authorities(target, permissions=pages))
            try:
                grants = validate_authorities(target, grants, pages)
            except DjangoValidationError as exc:
                raise ValidationError({"approval_authorities": exc.messages}) from exc
            confirmation = serializer.validated_data.pop('cross_department_confirmed', False)
            new_cross = {module: stage for module, stage in grants.items()
                         if is_cross_department(target.role, module) and before.get(module) != stage}
            if new_cross and confirmation is not True:
                raise ValidationError({'approval_authorities': 'Confirm cross-department approval assignments explicitly.'})
            if new_cross:
                from .staff_department import eligible_target
                if not eligible_target(target):
                    raise PermissionDenied('Protected or inactive staff cannot receive cross-department grants.')
            user = serializer.save(approval_authorities=grants)

            if user.organization_id:
                current_access = access_snapshot(user)
                if current_access != previous_access or previous_quota != user.action_quota_limit:
                    from .temporary_admin import revoke_sessions
                    revoke_sessions(user, timezone.now())
                if current_access != previous_access:
                    StaffAccessChange.objects.create(organization_id=user.organization_id,
                        actor_id=actor.pk, target_id=user.pk, before=previous_access, after=current_access)
                record_tenant_management_audit(
                    self.request,
                    user.organization,
                    "UPDATE",
                    "User",
                    user.pk,
                    f"Updated CRM permissions and approval authorities for user {user.pk}: {before} -> {grants}. Hourly quota override: {previous_quota} -> {user.action_quota_limit}. Cross-department assignments: {new_cross}.",
                )


# ============================================================
# CUSTOM JWT LOGIN
# ============================================================

@api_view(["POST"])
@permission_classes([AllowAny])
@authentication_classes([])
@throttle_classes([ScopedRateThrottle])
@cookie_auth_endpoint("login")
def custom_login(request):
    """
    Authenticate using email and password.

    Generate access and refresh tokens and persist the refresh token.
    """
    email = request.data.get("email", "").strip().lower()
    password = request.data.get("password", "")

    if not email or not password:
        return Response(
            {"detail": "Email and password are required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        user = User.objects.get(email__iexact=email)
    except User.DoesNotExist:
        user = None

    # Checked directly (rather than via authenticate()) so inactive
    # accounts still reach the is_active branch below instead of being
    # silently rejected as "invalid credentials" by the auth backend.
    if user is None or not user.check_password(password):
        return Response(
            {"detail": "Invalid email or password."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    if user.is_superuser or user.role in (User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER):
        return Response({"detail": "Invalid email or password."}, status=status.HTTP_401_UNAUTHORIZED)

    if request.data.get('locked_recovery') is True:
        from .mfa_service import start_locked_recovery_challenge
        return start_locked_recovery_challenge(user)

    if user.security_locked_at:
        return Response({"detail": "Account security lock active. Contact your security administrator."}, status=403)

    if not user.is_active:
        detail = (
            "Please verify your email before signing in."
            if user.role == User.Role.CUSTOMER
            else "This account is inactive."
        )
        return Response(
            {"detail": detail},
            status=status.HTTP_403_FORBIDDEN,
        )

    from .mfa_service import mfa_required, start_login_challenge
    if mfa_required(user):
        if user.role == User.Role.CUSTOMER:
            from .customer_email_login import start_customer_email_login
            return start_customer_email_login(user)
        return start_login_challenge(user)

    with transaction.atomic():
        locked = User.objects.select_for_update().get(pk=user.pk)
        if not locked.is_active or locked.security_locked_at or locked.is_superuser or locked.password != user.password or locked.role != user.role:
            return Response({"detail": "Sign in again."}, status=403)
        access_token, refresh_token = issue_session_tokens(locked)
        record_successful_login(locked, request)

    return Response(
        build_auth_response(
            user,
            access_token,
            refresh_token,
        ),
        status=status.HTTP_200_OK,
    )


custom_login.cls.throttle_scope = "auth-login"


# ============================================================
# CUSTOM JWT REFRESH
# ============================================================

@api_view(["POST"])
@permission_classes([AllowAny])
@authentication_classes([])
@throttle_classes([ScopedRateThrottle])
@cookie_auth_endpoint("refresh")
def custom_refresh(request):
    """Validate and rotate a refresh token."""
    raw_token = refresh_from_request(request)

    if not isinstance(raw_token, str) or not raw_token:
        return Response(
            {"detail": "Refresh token is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        user_id, token_jti, session_id = parse_refresh_token(raw_token)

    except (TokenError, KeyError, TypeError, ValueError):
        return Response(
            {"detail": "Invalid or expired refresh token."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    with transaction.atomic():
        # Use the same user -> session lock order as administrative revocation.
        # A rotated token remains evidence of replay until its signed expiry.
        try:
            user = User.objects.select_for_update().get(pk=user_id)
            session = AuthSession.objects.select_for_update().get(
                pk=session_id, user=user, revoked_at__isnull=True,
                expires_at__gt=timezone.now(),
            )
            stored_token = RefreshToken.objects.select_for_update().get(
                user=user, session=session, jti=token_jti,
                expires_at__gt=timezone.now(),
            )
        except (User.DoesNotExist, AuthSession.DoesNotExist, RefreshToken.DoesNotExist, ValueError):
            return Response({"detail": "Refresh token is invalid, expired, or revoked."},
                            status=status.HTTP_401_UNAUTHORIZED)

        if stored_token.revoked_at is not None:
            now = timezone.now()
            session.revoked_at = now
            session.save(update_fields=["revoked_at"])
            RefreshToken.objects.filter(session=session, revoked_at__isnull=True).update(revoked_at=now)
            from crm.security_alerts import record_staff_event
            # Telemetry is independent of the revocation transaction.
            transaction.on_commit(lambda: record_staff_event(user, 'REFRESH_TOKEN_REUSE'), robust=True)
            return Response({"detail": "Session revoked. Please sign in again.", "code": "session_revoked"},
                            status=status.HTTP_401_UNAUTHORIZED)

        if user.is_superuser or user.role in (User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER):
            return Response({"detail": "Invalid refresh token."}, status=status.HTTP_401_UNAUTHORIZED)

        if not user.is_active or user.security_locked_at:
            return Response(
                {"detail": "This account is inactive."},
                status=status.HTTP_403_FORBIDDEN,
            )

        from .mfa_service import session_mfa_valid
        if not session_mfa_valid(user, session):
            return Response({"detail": "MFA sign-in required."}, status=status.HTTP_401_UNAUTHORIZED)

        # Revoke the old token so it cannot be reused.
        stored_token.revoked_at = timezone.now()
        stored_token.save(update_fields=["revoked_at"])

        new_access_token, new_refresh_token = issue_session_tokens(user, session)

    return Response(
        build_auth_response(
            user,
            new_access_token,
            new_refresh_token,
        ),
        status=status.HTTP_200_OK,
    )


custom_refresh.cls.throttle_scope = "auth-login"


# ============================================================
# CUSTOM JWT LOGOUT
# ============================================================

@api_view(["POST"])
@permission_classes([AllowAny])
@authentication_classes([])
@cookie_auth_endpoint("logout")
def custom_logout(request):
    """Revoke the entire session and all of its refresh tokens."""
    raw_token = refresh_from_request(request)

    if not isinstance(raw_token, str) or not raw_token:
        return Response(
            {"detail": "Refresh token is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        user_id, token_jti, session_id = parse_refresh_token(raw_token)

    except (TokenError, KeyError, TypeError, ValueError):
        return Response(
            {"detail": "Invalid or expired refresh token."},
            status=status.HTTP_401_UNAUTHORIZED,
        )

    with transaction.atomic():
        # Serialize logout against rotation. A previously rotated (but still
        # signed and unexpired) refresh token can end its own session only.
        session = AuthSession.objects.select_for_update().filter(pk=session_id, user_id=user_id).first()
        if session is None or not RefreshToken.objects.filter(session=session, user_id=user_id, jti=token_jti).exists():
            return Response({"detail": "Unknown session."}, status=status.HTTP_400_BAD_REQUEST)
        if session.revoked_at is None:
            now = timezone.now()
            session.revoked_at = now
            session.save(update_fields=["revoked_at"])
            RefreshToken.objects.filter(session=session, revoked_at__isnull=True).update(revoked_at=now)

    return Response(
        {"detail": "Logout successful."},
        status=status.HTTP_200_OK,
    )


# ============================================================
# EMAIL VERIFICATION
# ============================================================

@api_view(["POST"])
@permission_classes([AllowAny])
def verify_email(request):
    """Activate an account using the token emailed at registration."""
    token = request.data.get("token")

    if not isinstance(token, str) or not token:
        return Response(
            {"detail": "A verification token is required."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    try:
        user_id = read_email_verification_token(token)
        user = User.objects.get(pk=user_id, role=User.Role.CUSTOMER, is_superuser=False)
    except (signing.BadSignature, User.DoesNotExist):
        return Response(
            {"detail": "This verification link is invalid or has expired."},
            status=status.HTTP_400_BAD_REQUEST,
        )

    if not user.is_active:
        user.is_active = True
        user.save(update_fields=["is_active"])

        if user.role == User.Role.CUSTOMER:
            from crm.storefront_utils import ensure_storefront_customer

            ensure_storefront_customer(user)

    return Response({"detail": "Your email has been verified. You can now sign in."})


@api_view(["POST"])
@permission_classes([AllowAny])
@throttle_classes([ScopedRateThrottle])
def resend_verification_email(request):
    """Resend the verification email for an unverified account."""
    email = str(request.data.get("email", "")).strip().lower()

    if email:
        user = User.objects.filter(email__iexact=email, is_active=False, role=User.Role.CUSTOMER, is_superuser=False).first()
        if user:
            send_verification_email(user)

    # Always respond generically so this endpoint cannot be used to enumerate accounts.
    return Response({
        "detail": "If an account with that email needs verification, we've sent a new link."
    })


resend_verification_email.cls.throttle_scope = "auth-email-verify"