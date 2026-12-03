from django.contrib import admin
from accounts.platform_admin import platform_site
from accounts.platform_security import platform_security_site
from django.urls import include, path
from crm.urls import storefront_account_urlpatterns, storefront_public_urlpatterns
from crm.razorpay_reconciliation import webhook
from .views import health_check

from accounts.invitation_views import activate_organization_admin, organization_admin_activated

from accounts.staff_invitation_views import activate_staff, staff_activated

from accounts.privileged_credentials import recover_organization_admin
from accounts.organization_security_invitation import activate as activate_organization_security

urlpatterns = [
    path("organization-security/activate/", activate_organization_security, name="organization-security-activate"),
    path("api/payments/razorpay/webhook/", webhook, name="razorpay-test-webhook"),
    path("organization-admin/recover/", recover_organization_admin, name="organization-admin-recover"),
    path("staff/activate/", activate_staff, name="staff-activate"),
    path("staff/activated/", staff_activated, name="staff-activated"),
    path("organization-admin/activate/", activate_organization_admin, name="organization-admin-activate"),
    path("organization-admin/activated/", organization_admin_activated, name="organization-admin-activated"),
    path("health/", health_check, name="health-check"),
    path("admin/", admin.site.urls),
    path("platform-admin/", platform_site.urls),
    path("platform-security/", platform_security_site.urls),

    path("api/auth/", include("accounts.urls")),
    path(
        "api/storefront/account/",
        include((storefront_account_urlpatterns, "storefront-account")),
    ),
    path(
        "api/storefront/",
        include((storefront_public_urlpatterns, "storefront-public")),
    ),
    path("api/crm/", include("crm.urls")),
]
