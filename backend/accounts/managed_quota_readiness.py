"""Explicit Upstash compatibility checks; never change live quota counters."""
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit
from uuid import uuid4


def managed_store_findings(quota_url, cache_url, quota_info, cache_info):
    """With None metadata, validate endpoint configuration before connecting."""
    blockers, advisories = [], []
    try:
        quota = urlsplit(quota_url)
        host = quota.hostname or ''
        if (quota.scheme != 'rediss' or not host.endswith('.upstash.io')
                or not quota.username or not quota.password or quota.port != 6379
                or quota.path not in ('', '/', '/0') or quota.query or quota.fragment):
            blockers.append('Upstash requires an authenticated rediss:// TCP URL, port 6379, DB 0 and no URL overrides.')
        if cache_url is not None:
            cache = urlsplit(cache_url)
            if (not cache.hostname or cache.hostname == host
                    or cache.hostname.endswith('.upstash.io')):
                blockers.append('Managed security Redis requires a separate non-Upstash application cache endpoint.')
    except (ValueError, TypeError, AttributeError):
        blockers.append('Managed quota or cache endpoint is invalid.')
    if quota_info is None:
        return blockers, advisories
    if quota_info.get('maxmemory_policy') != 'noeviction':
        blockers.append('Security quota Redis must use noeviction.')
    if quota_info.get('loading') not in (None, 0):
        blockers.append('Security quota Redis is loading.')
    if not cache_info or not cache_info.get('run_id'):
        blockers.append('Application cache identity could not be verified.')
    elif quota_info.get('run_id') and quota_info['run_id'] == cache_info['run_id']:
        blockers.append('Security quotas and application cache share a Redis instance.')
    if quota_info.get('evicted_keys') != 0:
        blockers.append('Managed quota Redis eviction history is nonzero or unknown; investigate before release.')
    advisories.append('Upstash mode: run_id, loading and AOF metadata may be unavailable; readiness uses endpoint checks and a live Lua probe, not proof of restart durability.')
    advisories.append('Verify provider persistence, primary-only routing, and dedicated database ownership. Free tier lacks additional replication redundancy.')
    if cache_url is None:
        advisories.append('Local probe has no application Redis to compare; repeat readiness on Render before migration.')
    return blockers, advisories


def probe_managed_quota(client, script, *, cache=None):
    """Exercise the actual quota Lua with unique keys, never production identities.

    TTLs are set by the quota script. If an incompatible provider errors midway,
    attempt cleanup only for the generated probe keys. No global key operations.
    """
    prefix = f'techgear:readiness:{{{uuid4().hex}}}'
    keys = [f'{prefix}:total', f'{prefix}:action:a', f'{prefix}:action:b']
    window = 5000

    def reserve(action, cost, mode='reserve'):
        result = client.eval(script, 2, keys[0], keys[action], window, 3, 2, cost, uuid4().hex, mode)
        if (not isinstance(result, (list, tuple)) or len(result) != 4
                or any(type(v) is not int for v in result) or result[3] < 0):
            raise ValueError('Invalid quota result')
        return result

    def expect(result, first_three, denied=False):
        if list(result[:3]) != first_three or ((result[3] > 0) != denied):
            raise ValueError('Unexpected quota semantics')

    try:
        expect(reserve(1, 2), [1, 2, 2])
        expect(reserve(1, 1), [0, 2, 2], denied=True)
        expect(reserve(2, 1, 'inspect'), [1, 2, 0])
        expect(reserve(2, 1), [1, 3, 1])
        expect(reserve(2, 1), [0, 3, 1], denied=True)
        for key in keys:
            ttl = client.pttl(key)
            if type(ttl) is not int or not 0 < ttl <= window + 1000:
                raise ValueError('Quota TTL missing or invalid')
        if cache is not None and cache.exists(*keys) != 0:
            raise ValueError('Quota probe is visible in application cache')
        # The key TTL is 6 seconds; do not mutate TTLs to manufacture expiry.
        deadline = time.monotonic() + 9
        while client.exists(*keys):
            if time.monotonic() >= deadline:
                raise ValueError('Quota probe expiry not confirmed')
            time.sleep(0.25)
        expect(reserve(1, 1), [1, 1, 1])
        # Competing requests must not both consume the last action unit.
        with ThreadPoolExecutor(max_workers=2) as executor:
            attempts = [executor.submit(reserve, 1, 1) for _ in range(2)]
            results = sorted((attempt.result() for attempt in attempts), key=lambda result: result[0])
        expect(results[0], [0, 2, 2], denied=True)
        expect(results[1], [1, 2, 2])
    finally:
        # Only UUID-scoped keys generated above, even on an exception.
        client.delete(*keys)
