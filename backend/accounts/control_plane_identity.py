"""Bind private gateway identity to the authenticated Django account."""
from django.conf import settings
from config.private_admin_boundary import IDENTITY_META


def gateway_identity_matches(request, user):
    if not getattr(settings, 'PRIVATE_ADMIN_IDENTITY_BINDING', False):
        return True  # preserve the existing non-private test/console policy
    identity = request.META.get(IDENTITY_META, '')
    if getattr(settings, 'PRIVATE_ADMIN_APPROVED_DEVICES', False):
        # Device admission is enforced by Tailscale policy, not client IP headers.
        # Still bind the authenticated Django role to an explicit account email.
        expected = getattr(settings, 'PRIVATE_ADMIN_ACCOUNT_LOGINS', {}).get(user.role)
        if user.role == 'ADMIN':
            window = getattr(settings, 'ROOT_MAINTENANCE_WINDOW', None)
            if (not window or not window.active()
                    or identity != getattr(settings, 'PRIVATE_ADMIN_DEVELOPER_LOGIN', None)):
                return False
        return bool(identity and identity in getattr(settings, 'PRIVATE_ADMIN_ALLOWED_LOGINS', ())
                    and expected and expected == user.email.strip().lower())
    return bool(identity and identity == user.email.strip().lower())


def root_window_matches(request):
    if not getattr(settings, 'PRIVATE_ADMIN_IDENTITY_BINDING', False):
        return True
    window = getattr(settings, 'ROOT_MAINTENANCE_WINDOW', None)
    return bool(window and window.active() and request.session.get('root_maintenance_window') == window.identifier)
