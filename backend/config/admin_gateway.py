"""Default-deny network admission guard for the three web control planes.

This is an application-side backstop, not a VPN or an identity provider.
"""
import hmac
import ipaddress
import re

from django.conf import settings
from django.core.exceptions import DisallowedHost
from django.http import HttpResponseNotFound


PROTECTED_PREFIXES = ('/admin', '/platform-admin', '/platform-security')
_SECRET_PATTERN = re.compile(r'[0-9a-f]{64}', re.ASCII)
_LOCAL_HOST_PATTERN = re.compile(r'(?:localhost|127\.0\.0\.1|testserver)(?::[0-9]{1,5})?', re.ASCII)
_PRIVATE_HOST_PATTERN = re.compile(r'[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+', re.ASCII)


def _peer(value):
    # Never derive the peer from a caller-supplied forwarding header.
    if not isinstance(value, str) or '%' in value:
        return None
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if address.is_unspecified or address.is_multicast:
        return None
    return address


def _allowed(request):
    mode = settings.ADMIN_GATEWAY_MODE
    if mode not in ('loopback', 'private'):
        return False
    peer = _peer(request.META.get('REMOTE_ADDR'))
    if peer is None:
        return False
    try:
        host = request.get_host().lower()
    except DisallowedHost:
        return False
    if mode == 'loopback':
        return peer.is_loopback and _LOCAL_HOST_PATTERN.fullmatch(host) is not None

    # Private mode needs a dedicated host, exact trusted peer addresses and a
    # server-only random credential. Invalid configuration always denies access.
    expected_host = settings.ADMIN_GATEWAY_HOST
    secret = settings.ADMIN_GATEWAY_SECRET
    trusted_peers = settings.ADMIN_GATEWAY_TRUSTED_PEERS
    if (not isinstance(expected_host, str) or len(expected_host) > 253
            or not _PRIVATE_HOST_PATTERN.fullmatch(expected_host)
            or expected_host in ('localhost', 'testserver')
            or not isinstance(secret, str) or not _SECRET_PATTERN.fullmatch(secret)
            or not isinstance(trusted_peers, (list, tuple)) or not trusted_peers):
        return False
    peers = [_peer(value) for value in trusted_peers]
    if None in peers or peer not in peers:
        return False
    # Raw Host must agree with Django's validated host. Forwarded host alone
    # never authorizes access. TLS at the trusted ingress is also mandatory.
    if (host != expected_host or request.META.get('HTTP_HOST', '').lower() != expected_host
            or not request.is_secure()):
        return False
    presented = request.META.get('HTTP_X_TECHGEAR_ADMIN_GATEWAY', '')
    return (isinstance(presented, str) and _SECRET_PATTERN.fullmatch(presented) is not None
            and hmac.compare_digest(secret, presented))


class PrivateAdminGatewayMiddleware:
    """Check every protected request before sessions, login, MFA or quotas."""
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Django resolves path_info, not forwarded URI headers. Include bare
        # paths to prevent the slash redirect from revealing the control plane.
        path = request.path_info
        if not any(path == prefix or path.startswith(prefix + '/') for prefix in PROTECTED_PREFIXES):
            return self.get_response(request)
        if not _allowed(request):
            response = HttpResponseNotFound('Not found.', content_type='text/plain; charset=utf-8')
        else:
            response = self.get_response(request)
        response['Cache-Control'] = 'private, no-store'
        return response
