"""Atomic rolling staff write-attempt quotas. Redis is the authoritative store."""
import logging
import math
from functools import lru_cache
from uuid import uuid4

from django.conf import settings
from redis import Redis
from redis.exceptions import RedisError
from rest_framework.exceptions import APIException, Throttled
from rest_framework.throttling import BaseThrottle

logger = logging.getLogger(__name__)
WINDOW_SECONDS = 3600
# Use Redis server time, prune and reserve both budgets in one atomic command.
# KEYS[1] is the combined staff budget; KEYS[2] is the action budget.
RESERVE_SCRIPT = '''
local t = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)
local window = tonumber(ARGV[1])
local total_limit = tonumber(ARGV[2])
local action_limit = tonumber(ARGV[3])
local cost = tonumber(ARGV[4])
local token = ARGV[5]
local counts = {}
local retry = 0
for i=1,#KEYS do
    redis.call('ZREMRANGEBYSCORE', KEYS[i], '-inf', now-window)
    counts[i] = redis.call('ZCARD', KEYS[i])
    local limit = i == 1 and total_limit or action_limit
    if counts[i]+cost > limit then
        local index = counts[i]+cost-limit-1
        local entry = redis.call('ZRANGE', KEYS[i], index, index, 'WITHSCORES')
        if #entry > 0 then
            retry = math.max(retry, tonumber(entry[2])+window-now)
        else
            retry = math.max(retry, window)
        end
    end
end
if retry > 0 then
    return {0, counts[1], counts[2], retry}
end
if ARGV[6] == 'inspect' then
    return {1, counts[1], counts[2], 0}
end
for i=1,#KEYS do
    if cost > 0 then
        for j=1,cost do
            redis.call('ZADD', KEYS[i], now, token .. ':' .. j)
        end
        redis.call('PEXPIRE', KEYS[i], window+1000)
    end
end
return {1, counts[1]+cost, counts[2]+cost, 0}
'''


class StaffQuotaExceeded(Throttled):
    """Distinguish authoritative action-budget denials from generic HTTP throttles."""


class QuotaUnavailable(APIException):
    status_code = 503
    default_detail = 'Action quota verification is temporarily unavailable. Please try again later.'
    default_code = 'quota_unavailable'


@lru_cache(maxsize=4)
def redis_client(url):
    options = {"socket_connect_timeout": 2, "socket_timeout": 2}
    if url.startswith("rediss://"):
        options.update(ssl_cert_reqs="required", ssl_check_hostname=True)
    return Redis.from_url(url, **options)


def _limits(action, user_limit=None):
    ceiling = settings.ACTION_QUOTA_TOTAL_LIMIT
    action_limit = settings.ACTION_QUOTA_ACTION_LIMITS.get(action, ceiling)
    if type(ceiling) is not int or type(action_limit) is not int or not 1 <= action_limit <= ceiling <= 1000:
        raise QuotaUnavailable()
    if user_limit is not None and (type(user_limit) is not int or not 1 <= user_limit <= 1000):
        raise QuotaUnavailable()
    total = ceiling if user_limit is None else min(ceiling, user_limit)
    return total, min(action_limit, total)


def quota_snapshot(user_id, action='overview', *, cost=0, user_limit=None, emergency=False, critical=False, reserve=True):
    """Reserve attempts, inspect with cost=0, or probe cost without reservation.

    The global user key deliberately does not include tenant/role/session so changing
    them cannot reset the user's combined quota. Both keys share a Redis hash tag.
    """
    if emergency and critical:
        raise ValueError('Quota budgets are mutually exclusive.')
    if emergency:
        total = action_limit = settings.EMERGENCY_ACTION_QUOTA_LIMIT
        if type(total) is not int or not 1 <= total <= 25:
            raise QuotaUnavailable()
    else:
        if critical:
            action = 'final-execution'  # server-owned shared bucket
        total, action_limit = _limits(action, user_limit)
        if critical:
            limit = settings.CRITICAL_APPROVAL_HOURLY_LIMIT
            if type(limit) is not int or not 1 <= limit <= 25:
                raise QuotaUnavailable()
            total = action_limit = min(total, action_limit, limit)
    if type(cost) is not int or cost < 0 or cost > min(total, action_limit):
        raise ValueError('Invalid action quota cost.')
    url = settings.ACTION_QUOTA_REDIS_URL
    if not url:
        raise QuotaUnavailable()
    prefix = f'{settings.ACTION_QUOTA_KEY_PREFIX}:{{staff:{int(user_id)}}}'
    if emergency:
        prefix += ':emergency'
    elif critical:
        prefix += ':critical'
    try:
        allowed, used, action_used, retry_ms = redis_client(url).eval(
            RESERVE_SCRIPT, 2, f'{prefix}:total', f'{prefix}:action:{action}',
            WINDOW_SECONDS * 1000, total, action_limit, cost, uuid4().hex, 'reserve' if reserve else 'inspect',
        )
    except (RedisError, ValueError, TypeError):
        logger.warning('Staff quota store unavailable', exc_info=False)
        raise QuotaUnavailable() from None
    return {'allowed': bool(allowed), 'limit': total, 'used': used,
            'remaining': max(0, total-used), 'action_limit': action_limit,
            'action_used': action_used, 'action_remaining': max(0, action_limit-action_used),
            'retry_after': math.ceil(retry_ms / 1000), 'window_seconds': WINDOW_SECONDS}


# Notification read-state is UI housekeeping, not a staff business write.
EXCLUDED_ROUTES = {'notification-read', 'notification-read-all'}
AUTH_WRITE_ROUTES = {'staff-sessions', 'staff-invitations', 'staff-detail', 'organization-list-create', 'recovery-decision', 'security-lock-decision', 'temporary-admin'}


def request_action(request):
    if request.method not in {'POST', 'PUT', 'PATCH', 'DELETE'}:
        return None
    match = request.resolver_match
    route = match.url_name if match else None
    if route in EXCLUDED_ROUTES:
        return None
    if not (request.path_info.startswith('/api/crm/') or route in AUTH_WRITE_ROUTES):
        return None
    route = route or (match.route if match else 'unclassified-crm-write')
    operation = {'POST': 'create', 'PUT': 'update', 'PATCH': 'update', 'DELETE': 'delete'}[request.method]
    # Resolver names are static, not object IDs supplied by a client.
    return f'{route}:{operation}'


# Only these server-resolved POST endpoints use the emergency budget. No client
# header, payload, role change or grant ID can choose a different quota bucket.
EMERGENCY_WRITE_ROUTES = frozenset({'recovery-decision', 'security-lock-decision', 'temporary-admin'})


def is_emergency_request(request):
    match = request.resolver_match
    return bool(request.method == 'POST' and request.path_info.startswith('/api/auth/')
                and match and match.url_name in EMERGENCY_WRITE_ROUTES)


def is_quota_actor(user):
    return bool(user and user.is_authenticated and user.is_active and user.role != 'CUSTOMER')


class StaffActionQuotaThrottle(BaseThrottle):
    def allow_request(self, request, view):
        if not settings.ACTION_QUOTA_ENABLED or not is_quota_actor(request.user):
            return True
        action = request_action(request)
        if not action:
            return True
        emergency = is_emergency_request(request)
        result = quota_snapshot(request.user.pk, action, cost=1, user_limit=request.user.action_quota_limit, emergency=emergency)
        if not result['allowed']:
            logger.info('Staff quota exhausted user_id=%s action=%s emergency=%s', request.user.pk, action, emergency)
            detail = 'Hourly emergency security action quota reached.' if emergency else 'Hourly staff action quota reached.'
            raise StaffQuotaExceeded(wait=max(1, result['retry_after']), detail=detail)
        return True
