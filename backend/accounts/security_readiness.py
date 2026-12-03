"""Read-only checks for the quota infrastructure used by security controls."""


def quota_store_findings(quota_info, cache_info):
    """Return (blocking findings, advisory findings) without exposing connection secrets."""
    blockers, advisories = [], []
    quota_id, cache_id = quota_info.get('run_id'), cache_info.get('run_id')
    if not quota_id or not cache_id:
        blockers.append('Redis instance identities could not be verified.')
    elif quota_id == cache_id:
        blockers.append('Security quotas and application cache share a Redis instance.')
    if quota_info.get('maxmemory_policy') != 'noeviction':
        blockers.append('Security quota Redis must use noeviction.')
    if quota_info.get('loading') != 0:
        blockers.append('Security quota Redis readiness could not be confirmed.')
    if quota_info.get('aof_enabled') != 1:
        advisories.append('Append-only persistence is not confirmed; verify quota survival across restart with the provider.')
    if quota_info.get('evicted_keys', 0) != 0:
        advisories.append('Quota Redis reports historical evictions; investigate before release.')
    return blockers, advisories
