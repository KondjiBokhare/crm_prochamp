"""Independent rolling budgets for authenticated platform control-plane writes."""
import logging
import math
from uuid import uuid4

from django.conf import settings
from django.http import HttpResponse
from redis.exceptions import RedisError

from .action_quotas import QuotaUnavailable, RESERVE_SCRIPT, WINDOW_SECONDS, redis_client

logger = logging.getLogger(__name__)
UNSAFE_METHODS = frozenset({'POST', 'PUT', 'PATCH', 'DELETE'})


def platform_quota_snapshot(operator_id, *, cost=0):
    """One combined budget per operator, regardless of session, panel or action."""
    limit = settings.PLATFORM_ACTION_QUOTA_LIMIT
    if type(limit) is not int or not 1 <= limit <= 25:
        raise QuotaUnavailable()
    if type(cost) is not int or not 0 <= cost <= limit:
        raise ValueError('Invalid platform quota cost.')
    if not settings.ACTION_QUOTA_REDIS_URL:
        raise QuotaUnavailable()
    prefix = f'{settings.ACTION_QUOTA_KEY_PREFIX}:{{platform:{int(operator_id)}}}'
    try:
        allowed, used, _, retry_ms = redis_client(settings.ACTION_QUOTA_REDIS_URL).eval(
            RESERVE_SCRIPT, 2, f'{prefix}:total', f'{prefix}:action:all',
            WINDOW_SECONDS * 1000, limit, limit, cost, uuid4().hex,
        )
    except (RedisError, ValueError, TypeError):
        logger.warning('Platform quota store unavailable')
        raise QuotaUnavailable() from None
    return {'allowed': bool(allowed), 'limit': limit, 'used': used,
            'remaining': max(0, limit - used), 'window_seconds': WINDOW_SECONDS,
            'retry_after': math.ceil(retry_ms / 1000)}


def platform_quota_error(status, retry_after=None):
    message = ('Hourly platform action quota reached. Please retry after the indicated interval.'
               if status == 429 else 'Platform quota verification temporarily unavailable. No write was performed.')
    response = HttpResponse(message, status=status, content_type='text/plain; charset=utf-8')
    response['Cache-Control'] = 'no-store'
    if retry_after is not None:
        response['Retry-After'] = str(max(1, retry_after))
    return response


def reserve_platform_write(request):
    """Called inside the AdminSite authorization and CSRF boundary, before writes."""
    if not settings.ACTION_QUOTA_ENABLED or request.method not in UNSAFE_METHODS:
        return None
    try:
        result = platform_quota_snapshot(request.user.pk, cost=1)
    except QuotaUnavailable:
        return platform_quota_error(503)
    if not result['allowed']:
        logger.warning('Platform action quota exhausted user_id=%s', request.user.pk)
        return platform_quota_error(429, result['retry_after'])
    return None
