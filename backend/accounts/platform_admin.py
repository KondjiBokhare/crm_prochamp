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


class PlatformInvitationAdmin(ModelAdmin):
    list_display = ('organization', 'email', 'created_at', 'expires_at', 'accepted_at', 'revoked_at')
    fields = ('organization', 'email', 'created_by', 'created_at', 'expires_at', 'accepted_at', 'revoked_at', 'accepted_user')
    readonly_fields = fields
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

    def add_view(self, request, form_url='', extra_context=None):
        from django.contrib import messages
        from django.core.exceptions import PermissionDenied
        from django.shortcuts import redirect, render
        from django.urls import reverse
        from django.utils import timezone
        from .invitation_forms import OrganizationInvitationForm
        from .organization_invitation import issue_invitation, deliver_invitation

        if not self.has_add_permission(request):
            raise PermissionDenied
        form = OrganizationInvitationForm(request.POST if request.method == 'POST' else None)
        if request.method == 'POST' and form.is_valid():
            try:
                invitation, code = issue_invitation(actor=request.user, **form.cleaned_data)
            except ValidationError as exc:
                form.add_error(None, exc)
            else:
                self.log_addition(request, invitation, 'Issued organization admin invitation.')
                try:
                    deliver_invitation(invitation, code)
                except Exception:
                    # Never log email contents, activation code or provider secrets.
                    type(invitation).objects.filter(pk=invitation.pk, accepted_at__isnull=True).update(revoked_at=timezone.now())
                    messages.error(request, 'Email delivery failed. Invitation revoked; you may retry.')
                else:
                    messages.success(request, 'Invitation sent. The recipient must activate their own account.')
                return redirect(reverse('platform_admin:accounts_organizationadmininvitation_changelist'))
        context = {**self.admin_site.each_context(request), 'title': 'Invite organization administrator', 'form': form, 'opts': self.model._meta}
        return render(request, 'accounts/organization_invitation_form.html', context)


from .models import OrganizationAdminInvitation
platform_site.register(OrganizationAdminInvitation, PlatformInvitationAdmin)
