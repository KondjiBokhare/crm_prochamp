"""Independent platform security control plane; no tenant or provisioning models."""
from .models import User
from .platform_admin import PlatformAdminSite, PlatformLoginForm
from .platform_mfa import SECURITY_SESSION_KEY


class PlatformSecurityLoginForm(PlatformLoginForm):
    expected_role = User.Role.PLATFORM_SECURITY_OFFICER


class PlatformSecuritySite(PlatformAdminSite):
    expected_role = User.Role.PLATFORM_SECURITY_OFFICER
    mfa_session_key = SECURITY_SESSION_KEY
    login_form = PlatformSecurityLoginForm
    site_header = 'TechGear Platform Security'
    site_title = 'TechGear Platform Security'
    index_title = 'Independent platform security'
    index_template = 'accounts/platform_security_index.html'


platform_security_site = PlatformSecuritySite(name='platform_security')
