"""Role permissions and the public account-API access matrix.

Basic role permissions are deliberately single-role.  An accounts view that
needs an Admin uses ``IsAdmin``; it never silently grants another staff role
the same access.
"""

from rest_framework.permissions import BasePermission, SAFE_METHODS

ADMIN_ROLE = "ADMIN"
CUSTOMER_ROLE = "CUSTOMER"


# Authoritative contract exposed by GET /api/auth/role-access/.
ACCOUNT_ROLE_ACCESS = {
    "SUPER_ADMIN": {
        "allowed": [
            "GET /api/auth/me/",
            "GET /api/auth/role-access/",
            "GET, POST /api/auth/organizations/",
            "GET /api/auth/staff/",
            "GET, PUT, PATCH /api/auth/staff/{id}/",
        ],
    },
    "ADMIN": {
        "allowed": [
            "GET /api/auth/me/",
            "GET /api/auth/role-access/",
            "GET /api/crm/audit-logs/ (own organization; administrator only)",
            "GET /api/auth/staff/ (own organization; requires userManagement)",
            "POST /api/auth/staff-invitations/ (own organization; requires userManagement)",
            "GET, PATCH /api/auth/staff/{id}/ (own organization; requires userManagement; not self or privileged targets; department transfer is separate)",
        ],
    },
    "CUSTOMER": {"allowed": ["GET /api/auth/me/", "GET /api/auth/role-access/"]},
    "SALES": {"allowed": ["GET /api/auth/me/", "GET /api/auth/role-access/"]},
    "MARKETING": {"allowed": ["GET /api/auth/me/", "GET /api/auth/role-access/"]},
    "SUPPORT": {"allowed": ["GET /api/auth/me/", "GET /api/auth/role-access/"]},
    "OPERATIONS": {"allowed": ["GET /api/auth/me/", "GET /api/auth/role-access/"]},
    "MANAGEMENT": {"allowed": ["GET /api/auth/me/", "GET /api/auth/role-access/"]},
    "ANALYST": {"allowed": ["GET /api/auth/me/", "GET /api/auth/role-access/"]},
    "FINANCE": {"allowed": ["GET /api/auth/me/", "GET /api/auth/role-access/"]},
}

CRM_READ_ROLES = {
    "SALES",
    "MARKETING",
    "SUPPORT",
    "OPERATIONS",
    "MANAGEMENT",
}

CRM_WRITE_METHODS = {"POST", "PUT", "PATCH"}

# Base role permission
class HasRole(BasePermission):
    """Allow authenticated users with specified roles."""

    allowed_roles = ()

    def has_permission(self, request, view):
        user = request.user

        return bool(
            user
            and user.is_authenticated
            and user.role in self.allowed_roles
        )


class IsSuperAdmin(BasePermission):
    """Allow only a Django superuser to perform global operations."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_superuser)


class IsSuperAdminOrOrganizationAdmin(BasePermission):
    """Allow a superadmin or an Admin assigned to an organization."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and (
                user.is_superuser
                or (
                    user.role == ADMIN_ROLE
                    and user.organization_id is not None
                )
            )
        )


class IsOrganizationAdmin(BasePermission):
    """Allow an organization-scoped Admin, not a platform superuser."""

    def has_permission(self, request, view):
        user = request.user

        return bool(
            user
            and user.is_authenticated
            and not user.is_superuser
            and user.role == "ADMIN"
            and user.organization_id is not None
        )

# Single-role permissions for accounts APIs

class IsAdmin(HasRole):
    allowed_roles = ("ADMIN",)

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and (user.is_superuser or user.role == ADMIN_ROLE)
        )


class IsSales(HasRole):
    allowed_roles = ("SALES",)


class IsMarketing(HasRole):
    allowed_roles = ("MARKETING",)


class IsSupport(HasRole):
    allowed_roles = ("SUPPORT",)


class IsOperations(HasRole):
    allowed_roles = ("OPERATIONS",)


class IsManagement(HasRole):
    allowed_roles = ("MANAGEMENT",)


class IsAnalyst(HasRole):
    allowed_roles = ("ANALYST",)


# These are legacy CRM policies. They are not used by any accounts API.
# CRM will be moved to its own role policy module separately so this app can
# eventually expose only the single-role permissions above.
class IsAdminOrManagement(HasRole):
    allowed_roles = ("ADMIN", "MANAGEMENT")


class IsMarketingOrAdmin(HasRole):
    allowed_roles = ("ADMIN", "MARKETING")


# Admin and read-only permissions

class IsAdminOrReadOnly(BasePermission):
    """Admin has full access; other authenticated users can read."""

    def has_permission(self, request, view):
        user = request.user

        if not user or not user.is_authenticated:
            return False

        if user.is_superuser or user.role == ADMIN_ROLE:
            return True

        return request.method in SAFE_METHODS


class IsAdminOrRoleReadOnly(BasePermission):
    """Admin has full access; configured roles have read-only access."""

    allowed_read_roles = set()

    def has_permission(self, request, view):
        user = request.user

        if not user or not user.is_authenticated:
            return False

        if user.is_superuser or user.role == ADMIN_ROLE:
            return True

        return (
            request.method in SAFE_METHODS
            and user.role in self.allowed_read_roles
        )


class IsSalesReadOnlyOrAdmin(IsAdminOrRoleReadOnly):
    allowed_read_roles = CRM_READ_ROLES


class IsSupportReadOnlyOrAdmin(IsAdminOrRoleReadOnly):
    allowed_read_roles = CRM_READ_ROLES


class IsCRMRoleOrAdminReadOnly(IsAdminOrRoleReadOnly):
    allowed_read_roles = CRM_READ_ROLES

# Shared read/write permission base
class CRMReadWritePermission(BasePermission):
    """
    Admin: full access.
    Configured CRM roles: read-only or restricted write access.
    """

    read_roles = CRM_READ_ROLES
    write_roles = set()
    write_methods = CRM_WRITE_METHODS

    def has_permission(self, request, view):
        user = request.user

        if not user or not user.is_authenticated:
            return False

        # Administrators bypass role-specific restrictions.
        if user.is_superuser or user.role == ADMIN_ROLE:
            return True

        # Read access for permitted CRM roles.
        if request.method in SAFE_METHODS:
            return user.role in self.read_roles

        # Restricted write access; DELETE is not allowed by default.
        return (
            user.role in self.write_roles
            and request.method in self.write_methods
        )


# CRM resource-specific permissions
class IsSalesWriteOrSupportReadOnly(CRMReadWritePermission):
    """
    Sales: create and update.
    Support and other configured CRM roles: read-only.
    Admin: full access.
    """

    write_roles = {"SALES"}


class IsInteractionAllowed(CRMReadWritePermission):
    """
    Sales and Support: create and update interactions.
    Other configured CRM roles: read-only.
    Admin: full access.
    """

    write_roles = {"SALES", "SUPPORT"}


class IsSegmentAllowed(CRMReadWritePermission):
    """
    Marketing: create and update segments.
    Other configured CRM roles: read-only.
    Admin: full access.
    """

    write_roles = {"MARKETING"}


class IsCampaignAllowed(CRMReadWritePermission):
    """
    Marketing: create and update campaigns.
    Other configured CRM roles: read-only.
    Admin: full access.
    """

    write_roles = {"MARKETING"}


class IsCustomer(HasRole):
    """Allow customers and superusers."""
    allowed_roles = (CUSTOMER_ROLE,)


class IsCustomerOwnerOrAdmin(BasePermission):
    """
    Allow customers to access their own objects.
    Administrators and superusers can access any object.

    Requires the object to have a `user` attribute
    referencing its owner.
    """

    def has_permission(self, request, view):
        user = request.user

        return bool(user and user.is_authenticated)

    def has_object_permission(self, request, view, obj):
        user = request.user

        if user.is_superuser or user.role == ADMIN_ROLE:
            return True

        return (
            user.role == CUSTOMER_ROLE
            and getattr(obj, "user_id", None) == user.id
        )


class IsPublicProductReadOnly(BasePermission):
    """
    Anyone can read public storefront resources.
    Only authenticated, authorized users can write.
    """

    def has_permission(self, request, view):
        if request.method in SAFE_METHODS:
            return True

        user = request.user

        return bool(
            user
            and user.is_authenticated
            and (
                user.is_superuser
                or user.role == ADMIN_ROLE
            )
        )


class IsActiveOrganizationEmployee(BasePermission):
    """Allow active non-customer accounts attached to an organization."""

    message = "An active organization staff account is required."

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and user.is_active
            and user.role not in {CUSTOMER_ROLE, "PLATFORM_ADMIN", "PLATFORM_SECURITY_OFFICER", ADMIN_ROLE}
            and not user.is_superuser
            and user.organization_id is not None
        )


class HasCRMPagePermission(BasePermission):
    """
    Enforce individual CRM page permissions on API endpoints.

    Each protected view must define:
        crm_page_permission = "products"

    Every CRM employee, including platform administrators using the CRM API,
    must have the exact key in crm_permissions.
    """

    message = "You do not have permission to access this CRM module."

    def has_permission(self, request, view):
        user = request.user

        if (
            not user
            or not user.is_authenticated
            or not user.is_active
            or user.role in {CUSTOMER_ROLE, "PLATFORM_ADMIN", "PLATFORM_SECURITY_OFFICER"}
            or user.organization_id is None
        ):
            return False

        page_key = getattr(
            view,
            "crm_page_permission",
            None,
        )

        # Fail closed if a view has no configured page key.
        if not page_key:
            return False

        if page_key == "auditLogs":
            return IsAuditLogReader().has_permission(request, view)

        # Organization administrators cannot inherit business access from
        # historical page grants. Staff cannot use administrative pages.
        if not user.is_superuser:
            if user.role == ADMIN_ROLE and page_key != "userManagement":
                return False
            if user.role != ADMIN_ROLE and page_key == "userManagement":
                return False

        permissions = getattr(
            user,
            "crm_permissions",
            [],
        )

        if not isinstance(permissions, list):
            return False

        return page_key in permissions


class IsOrganizationAdminWithCRMPagePermission(BasePermission):
    """Require both the Admin designation and assigned page access."""

    def has_permission(self, request, view):
        user = request.user
        return bool(
            user
            and user.is_authenticated
            and not user.is_superuser
            and user.role == ADMIN_ROLE
            and user.organization_id is not None
            and HasCRMPagePermission().has_permission(request, view)
        )


class IsSuperAdminOrOrganizationAdminWithCRMPagePermission(BasePermission):
    """Allow platform admins, or organization Admins with assigned access."""

    def has_permission(self, request, view):
        user = request.user
        if not user or not user.is_authenticated or not user.is_active:
            return False
        if user.is_superuser:
            return True
        return IsOrganizationAdminWithCRMPagePermission().has_permission(
            request,
            view,
        )


class IsAuditLogReader(BasePermission):
    """Organization administrators only; legacy staff page grants confer no access."""

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active
                    and user.role == ADMIN_ROLE and user.organization_id is not None
                    and not user.is_superuser and not user.security_locked_at)
