"""Pre-authentication rolling attempt budgets shared by both platform login sites."""
import ipaddress
import logging
import math
import unicodedata
from uuid import uuid4

from django.conf import settings
from django.http import HttpResponse
from django.utils.crypto import salted_hmac
from redis.exceptions import RedisError

from .action_quotas import RESERVE_SCRIPT, redis_client

logger = logging.getLogger(__name__)
WINDOW_SECONDS = 900


def _account_identity(value):
    # Match Django UsernameField's normalization; fold case to avoid splitting
    # budgets for spelling variations. Malformed input is still rate limited.
    if len(value) > 254:
        return 'invalid-identifier'
    return unicodedata.normalize('NFKC', value).strip().casefold() or 'empty-identifier'


def _network_identity(value):
    # Never trust caller-controlled X-Forwarded-For or similar headers.
    try:
        address = ipaddress.ip_address(value or '')
    except ValueError:
        return 'unknown-peer'
    if isinstance(address, ipaddress.IPv6Address):
        if address.ipv4_mapped:
            return str(address.ipv4_mapped)
        return str(ipaddress.ip_network(f'{address}/64', strict=False))
    return str(address)


def login_keys(request):
    prefix = f'{settings.ACTION_QUOTA_KEY_PREFIX}:{{platform-login}}'
    account = salted_hmac('platform-login-account', _account_identity(request.POST.get('username', '')), algorithm='sha256').hexdigest()
    network = salted_hmac('platform-login-peer', _network_identity(request.META.get('REMOTE_ADDR')), algorithm='sha256').hexdigest()
    return f'{prefix}:account:{account}', f'{prefix}:peer:{network}'


def _error(status, retry_after=None):
    message = ('Too many platform sign-in attempts. Please retry after the indicated interval.'
               if status == 429 else 'Platform sign-in verification is temporarily unavailable. Please try again later.')
    response = HttpResponse(message, status=status, content_type='text/plain; charset=utf-8')
    response['Cache-Control'] = 'no-store'
    if retry_after is not None:
        response['Retry-After'] = str(max(1, retry_after))
    return response


def reserve_platform_login(request):
    """Reserve before password verification; no user lookup or outcome-specific reset.

    All admitted POST attempts, including successful and malformed submissions,
    use the same budgets. This prevents concurrent check-then-increment races.
    """
    if request.method != 'POST' or not settings.PLATFORM_LOGIN_LIMIT_ENABLED:
        return None
    account_limit = settings.PLATFORM_LOGIN_ACCOUNT_LIMIT
    peer_limit = settings.PLATFORM_LOGIN_PEER_LIMIT
    url = settings.ACTION_QUOTA_REDIS_URL
    if (type(account_limit) is not int or type(peer_limit) is not int
            or not 1 <= account_limit <= 8 or not 1 <= peer_limit <= 30 or not url):
        return _error(503)
    try:
        allowed, _, _, retry_ms = redis_client(url).eval(
            RESERVE_SCRIPT, 2, *login_keys(request), WINDOW_SECONDS * 1000,
            account_limit, peer_limit, 1, uuid4().hex,
        )
    except (RedisError, ValueError, TypeError):
        logger.warning('Platform login quota store unavailable')
        return _error(503)
    if not allowed:
        logger.warning('Platform login attempt budget exhausted')
        return _error(429, math.ceil(retry_ms / 1000))
    return None
