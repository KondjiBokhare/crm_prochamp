"""Best-effort security telemetry, independent of the audit signature chain.

No request body, URL parameters, credentials, IP or arbitrary text are stored.
Do not use these counters to grant privileges or replace existing enforcement.
"""
import logging
from datetime import timedelta

from django.db import DatabaseError, transaction
from django.db.models import F, Q
from django.utils import timezone

from .security_alert_rules import RULES, LOOKBACK_HOURS, ALERT_LIMIT, window_start

logger = logging.getLogger(__name__)
TENANT_ROLES = frozenset({'ADMIN', 'SALES', 'MARKETING', 'SUPPORT', 'OPERATIONS', 'MANAGEMENT', 'ANALYST', 'FINANCE'})


def tenant_actor(actor):
    return bool(actor and actor.is_authenticated and actor.is_active and not actor.is_superuser
                and actor.organization_id and actor.role in TENANT_ROLES)


def record_staff_event(actor, kind):
    if tenant_actor(actor):
        record_event(actor.organization_id, actor.pk, kind)


def record_event(organization_id, actor_id, kind):
    from .models import StaffSecurityEvent
    if kind not in RULES or not organization_id or (not actor_id and kind != 'AUDIT_INTEGRITY_FAILED'):
        return
    now = timezone.now()
    threshold, severity = RULES[kind]
    try:
        with transaction.atomic():
            row, created = StaffSecurityEvent.objects.select_for_update().get_or_create(
                organization_id=organization_id, actor_id=actor_id, kind=kind, window_start=window_start(now),
                defaults={'event_count': 1, 'last_seen': now},
            )
            count = 1 if created else row.event_count + 1
            if not created:
                StaffSecurityEvent.objects.filter(pk=row.pk).update(event_count=F('event_count') + 1,
                                                                  last_seen=max(row.last_seen, now))
            if count == threshold:
                logger.warning('Staff security alert tenant=%s actor=%s kind=%s severity=%s count=%s',
                               organization_id, actor_id, kind, severity, count)
    except DatabaseError:
        # The existing denial still applies; do not leak DB error text or alter the response.
        logger.error('Staff security telemetry unavailable tenant=%s actor=%s kind=%s', organization_id, actor_id, kind)


def recent_alerts(organization_id):
    from .models import StaffSecurityEvent
    from accounts.models import User
    now = timezone.now()
    qualifying = Q()
    for kind, (threshold, _) in RULES.items():
        qualifying |= Q(kind=kind, event_count__gte=threshold)
    rows = list(StaffSecurityEvent.objects.filter(qualifying, organization_id=organization_id,
                last_seen__gte=now - timedelta(hours=LOOKBACK_HOURS)).order_by('-last_seen', '-pk')[:ALERT_LIMIT+1])
    truncated = len(rows) > ALERT_LIMIT
    rows = rows[:ALERT_LIMIT]
    # A transferred actor must not expose details from another tenant.
    emails = dict(User.objects.filter(organization_id=organization_id, pk__in=[row.actor_id for row in rows])
                  .values_list('pk', 'email'))
    return {'results': [{'id': row.pk, 'actor_id': row.actor_id or None, 'actor_email': emails.get(row.actor_id),
                         'kind': row.kind, 'severity': RULES[row.kind][1], 'event_count': row.event_count,
                         'window_start': row.window_start.isoformat(), 'last_seen': row.last_seen.isoformat()}
                        for row in rows], 'truncated': truncated, 'lookback_hours': LOOKBACK_HOURS}
