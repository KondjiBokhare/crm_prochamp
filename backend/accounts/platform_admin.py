"""Restricted platform control plane; no generic User or CRM model admin."""
from django.conf import settings
from django.contrib.admin import AdminSite, ModelAdmin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError
from django.http import Http404

from .models import Organization, User


def is_platform_admin(user):
    return bool(
        settings.PLATFORM_ADMIN_ENABLED
        and user.is_authenticated and user.is_active and user.is_staff
        and not user.is_superuser and user.role == User.Role.PLATFORM_ADMIN
        and user.organization_id is None
    )


class PlatformLoginForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not is_platform_admin(user):
            raise ValidationError("Invalid credentials for this site.", code="invalid_login")


class PlatformAdminSite(AdminSite):
    login_form = PlatformLoginForm
    site_header = "TechGear Platform Administration"
    site_title = "TechGear Platform"
    index_title = "Organization provisioning"
    site_url = None
    enable_nav_sidebar = False

    def has_permission(self, request):
        return is_platform_admin(request.user)

    def login(self, request, extra_context=None):
        if not settings.PLATFORM_ADMIN_ENABLED:
            raise Http404
        return super().login(request, extra_context=extra_context)


class PlatformOrganizationAdmin(ModelAdmin):
    list_display = ("name", "created_at", "updated_at")
    search_fields = ("name",)
    fields = ("name",)
    actions = None
    view_on_site = False

    def has_module_permission(self, request):
        return is_platform_admin(request.user)

    def has_view_permission(self, request, obj=None):
        return is_platform_admin(request.user)

    def has_add_permission(self, request):
        return is_platform_admin(request.user)

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


platform_site = PlatformAdminSite(name="platform_admin")
platform_site.register(Organization, PlatformOrganizationAdmin)
