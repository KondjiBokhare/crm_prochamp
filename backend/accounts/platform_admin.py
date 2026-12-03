"""Restricted platform control plane; no generic User or CRM model admin."""
from functools import wraps
from .control_plane_identity import gateway_identity_matches

from django import forms
from django.conf import settings
from django.contrib.admin import AdminSite, ModelAdmin
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError
from django.http import Http404, JsonResponse
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST, require_safe

from .platform_mfa import (SESSION_KEY, SESSION_SECONDS, verify_platform_totp,
                           valid_platform_session, revoke_platform_session)

from .models import Organization, User
from .action_quotas import QuotaUnavailable
from .platform_login_limits import reserve_platform_login
from .platform_quotas import platform_quota_snapshot, platform_quota_error, reserve_platform_write


def is_platform_identity(user, expected_role):
    return bool(
        settings.PLATFORM_ADMIN_ENABLED
        and user.is_authenticated and user.is_active and user.is_staff
        and not user.is_superuser and user.role == expected_role
        and expected_role in (User.Role.PLATFORM_ADMIN, User.Role.PLATFORM_SECURITY_OFFICER)
        and user.organization_id is None and not user.security_locked_at
    )


def is_platform_admin(user):
    return is_platform_identity(user, User.Role.PLATFORM_ADMIN)


class PlatformLoginForm(AdminAuthenticationForm):
    expected_role = User.Role.PLATFORM_ADMIN
    otp = forms.CharField(label="Authenticator code", max_length=6,
                          widget=forms.PasswordInput(attrs={'autocomplete': 'one-time-code', 'inputmode': 'numeric'}))

    def confirm_login_allowed(self, user):
        super().confirm_login_allowed(user)
        if not is_platform_identity(user, self.expected_role) or not gateway_identity_matches(self.request, user):
            raise ValidationError("Invalid credentials for this site.", code="invalid_login")
        proof = verify_platform_totp(user, self.cleaned_data.get('otp', ''), self.expected_role)
        if not proof:
            raise ValidationError("Invalid credentials or authenticator code. Contact the platform operator if needed.", code="invalid_login")
        self.request.platform_mfa_proof = proof


class PlatformAdminSite(AdminSite):
    expected_role = User.Role.PLATFORM_ADMIN
    mfa_session_key = SESSION_KEY
    login_form = PlatformLoginForm
    login_template = "accounts/platform_login.html"
    site_header = "TechGear Platform Administration"
    site_title = "TechGear Platform"
    index_title = "Organization provisioning"
    site_url = None
    index_template = "accounts/platform_admin_index.html"
    enable_nav_sidebar = False

    def get_urls(self):
        from django.urls import path
        from .privileged_incidents import incident_view
        from .privileged_credentials import credentials_view
        from .privileged_unlock import unlock_view
        from .incident_investigation import investigation_view
        from .permission_rollback import rollback_view
        from .staff_remediation import remediation_view
        from .staff_restoration import restoration_view
        from .temporary_admin import grant_view
        from .organization_security_invitation import invitation_view
        return [path("organization-security-invitations/", self.admin_view(invitation_view(self)), name="organization_security_invitation"),
                path("action-quota/", self.admin_view(self.action_quota), name="action_quota"),
                path("temporary-admin/", self.admin_view(grant_view(self)), name="temporary_admin"),
                path("staff-restoration/", self.admin_view(restoration_view(self)), name="staff_restoration"),
                path("staff-remediation/", self.admin_view(remediation_view(self)), name="staff_remediation"),
                path("permission-rollback/", self.admin_view(rollback_view(self)), name="permission_rollback"),
                path("investigation/", self.admin_view(investigation_view(self)), name="incident_investigation"),
                path("incidents/", self.admin_view(incident_view(self)), name="privileged_incidents"),
                path("credential-recovery/", self.admin_view(credentials_view(self)), name="privileged_credentials"),
                path("account-unlock/", self.admin_view(unlock_view(self)), name="privileged_unlock")] + super().get_urls()

    def admin_view(self, view, cacheable=False):
        # Django's outer wrapper checks the live platform session and CSRF first.
        # The exact logout method is exempt so exhaustion/outage cannot trap sessions.
        if view == self.logout:
            return super().admin_view(view, cacheable=cacheable)

        @wraps(view)
        def guarded(request, *args, **kwargs):
            blocked = reserve_platform_write(request)
            if blocked is not None:
                return blocked
            return view(request, *args, **kwargs)

        return super().admin_view(guarded, cacheable=cacheable)

    @method_decorator(require_safe)
    def action_quota(self, request):
        if not settings.ACTION_QUOTA_ENABLED:
            response = JsonResponse({'enabled': False})
        else:
            try:
                snapshot = platform_quota_snapshot(request.user.pk)
            except QuotaUnavailable:
                return platform_quota_error(503)
            response = JsonResponse({'enabled': True, **snapshot})
        response['Cache-Control'] = 'no-store'
        return response

    def has_permission(self, request):
        return (is_platform_identity(request.user, self.expected_role)
                and gateway_identity_matches(request, request.user)
                and valid_platform_session(request, self.mfa_session_key))

    @method_decorator(sensitive_post_parameters("password", "otp"))
    @method_decorator(csrf_protect)
    def login(self, request, extra_context=None):
        if not settings.PLATFORM_ADMIN_ENABLED:
            raise Http404
        blocked = reserve_platform_login(request)
        if blocked is not None:
            return blocked
        response = super().login(request, extra_context=extra_context)
        proof = getattr(request, 'platform_mfa_proof', None)
        if request.method == 'POST' and response.status_code == 302 and proof and is_platform_identity(request.user, self.expected_role):
            revoke_platform_session(request, self.mfa_session_key)
            request.session.cycle_key()
            request.session[self.mfa_session_key] = proof
            request.session.set_expiry(SESSION_SECONDS)
        response['Cache-Control'] = 'no-store'
        return response

    @method_decorator(require_POST)
    @method_decorator(csrf_protect)
    def logout(self, request, extra_context=None):
        revoke_platform_session(request, self.mfa_session_key)
        return super().logout(request, extra_context=extra_context)


class PlatformOrganizationAdmin(ModelAdmin):
    list_display = ("name", "created_at", "updated_at")
    search_fields = ("name",)
    fields = ("name",)
    actions = None
    view_on_site = False

    def has_module_permission(self, request):
        return self.admin_site.has_permission(request)

    def has_view_permission(self, request, obj=None):
        return self.admin_site.has_permission(request)

    def has_add_permission(self, request):
        return self.admin_site.has_permission(request)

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
        return self.admin_site.has_permission(request)

    def has_view_permission(self, request, obj=None):
        return self.admin_site.has_permission(request)

    def has_add_permission(self, request):
        return self.admin_site.has_permission(request)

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
