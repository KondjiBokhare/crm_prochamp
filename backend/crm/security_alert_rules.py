"""Server-owned detection rules. Fixed UTC windows, not rolling limits."""
from datetime import timezone

RULES = {
    'ACTION_MFA_INVALID': (3, 'HIGH'),
    'PERMISSION_DENIED': (5, 'HIGH'),
    'ACTION_QUOTA_DENIED': (3, 'MEDIUM'),
    'REFRESH_TOKEN_REUSE': (1, 'HIGH'),
    'AUDIT_INTEGRITY_FAILED': (1, 'CRITICAL'),
}
WINDOW_MINUTES = 15
LOOKBACK_HOURS = 24
ALERT_LIMIT = 100


def window_start(now):
    if now.tzinfo is None or now.utcoffset() is None:
        raise ValueError('Timezone-aware time required.')
    utc = now.astimezone(timezone.utc)
    return utc.replace(minute=utc.minute // WINDOW_MINUTES * WINDOW_MINUTES, second=0, microsecond=0)
