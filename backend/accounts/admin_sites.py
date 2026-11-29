"""Separate privileged Django session entry points."""
from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError


def is_root(user):
    return bool(user.is_authenticated and user.is_active and user.is_staff and user.is_superuser)


class RootLoginForm(AdminAuthenticationForm):
    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not is_root(user):
            raise ValidationError("Invalid credentials for this site.", code="invalid_login")


class RootAdminSite(AdminSite):
    login_form = RootLoginForm
    site_header = "TechGear Root Administration"

    def has_permission(self, request):
        return is_root(request.user)
