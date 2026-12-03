"""Root maintenance is isolated from both platform panels and tenant APIs."""
from functools import wraps
from .control_plane_identity import gateway_identity_matches, root_window_matches

from django import forms
from django.conf import settings
from django.contrib.admin import AdminSite
from django.contrib.admin.forms import AdminAuthenticationForm
from django.core.exceptions import ValidationError
from django.http import Http404
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.debug import sensitive_post_parameters
from django.views.decorators.http import require_POST, require_safe

ROOT_SESSION_KEY = 'root_mfa_session'
ROOT_SESSION_SECONDS = 600


def root_identity(user):
    return bool(user.is_authenticated and user.is_active and user.is_staff and user.is_superuser
                and user.organization_id is None and user.role == 'ADMIN' and not user.security_locked_at)


def is_root(user):
    return settings.ROOT_ADMIN_ENABLED and root_identity(user)


class RootLoginForm(AdminAuthenticationForm):
    otp = forms.CharField(label='Authenticator code', max_length=6,
        widget=forms.PasswordInput(attrs={'autocomplete': 'one-time-code', 'inputmode': 'numeric'}))

    def confirm_login_allowed(self, user):
        from .platform_mfa import verify_platform_totp
        super().confirm_login_allowed(user)
        if not is_root(user) or not gateway_identity_matches(self.request, user):
            raise ValidationError('Invalid credentials for this site.', code='invalid_login')
        proof = verify_platform_totp(user, self.cleaned_data.get('otp', ''), expected_role=None)
        if not proof:
            raise ValidationError('Invalid credentials or authenticator code.', code='invalid_login')
        self.request.root_mfa_proof = proof


class RootAdminSite(AdminSite):
    login_form = RootLoginForm
    login_template = 'accounts/root_login.html'
    index_template = 'accounts/root_index.html'
    site_header = 'TechGear Root Maintenance'
    site_title = 'TechGear Root Maintenance'
    site_url = None
    enable_nav_sidebar = False

    def get_app_list(self, request, app_label=None):
        # No generic model admin links, even in maintenance mode.
        return []

    def has_permission(self, request):
        from .platform_mfa import valid_platform_session
        return (is_root(request.user) and gateway_identity_matches(request, request.user)
                and root_window_matches(request) and valid_platform_session(request, ROOT_SESSION_KEY))

    def admin_view(self, view, cacheable=False):
        # Keep reverse URL names compatible, but expose only the status page and logout.
        guarded = super().admin_view(view, cacheable=cacheable)
        allowed = view in (self.index, self.logout)

        @wraps(guarded)
        def restricted(request, *args, **kwargs):
            if not settings.ROOT_ADMIN_ENABLED or not allowed:
                raise Http404
            return guarded(request, *args, **kwargs)
        return restricted

    @method_decorator(require_safe)
    def index(self, request, extra_context=None):
        return super().index(request, extra_context=extra_context)

    @method_decorator(sensitive_post_parameters('password', 'otp'))
    @method_decorator(csrf_protect)
    def login(self, request, extra_context=None):
        from .platform_login_limits import reserve_platform_login
        from .platform_mfa import revoke_platform_session
        if not settings.ROOT_ADMIN_ENABLED:
            raise Http404
        blocked = reserve_platform_login(request)
        if blocked is not None:
            return blocked
        response = super().login(request, extra_context=extra_context)
        proof = getattr(request, 'root_mfa_proof', None)
        if request.method == 'POST' and response.status_code == 302 and proof and is_root(request.user):
            revoke_platform_session(request, ROOT_SESSION_KEY)
            request.session.cycle_key()
            request.session[ROOT_SESSION_KEY] = proof
            window = getattr(settings, 'ROOT_MAINTENANCE_WINDOW', None)
            if window is not None:
                request.session['root_maintenance_window'] = window.identifier
            request.session.set_expiry(ROOT_SESSION_SECONDS)
        response['Cache-Control'] = 'no-store'
        return response

    @method_decorator(require_POST)
    @method_decorator(csrf_protect)
    def logout(self, request, extra_context=None):
        from .platform_mfa import revoke_platform_session
        revoke_platform_session(request, ROOT_SESSION_KEY)
        return super().logout(request, extra_context=extra_context)
