"""Additional risk controls; existing request throttling remains authoritative.

Bulk operations debit extra logical records from the same request budget. High-risk
final executions also debit an independent shared actor budget. Redis reservations
are deliberately not refunded after DB rollback (attempt-based abuse prevention).
"""
import logging

from django.conf import settings
from rest_framework.exceptions import ValidationError

from .action_quotas import _limits, is_quota_actor, quota_snapshot, request_action, QuotaUnavailable, StaffQuotaExceeded

logger = logging.getLogger(__name__)

# These are server-side module/action pairs, taken from validated proposals.
# Do not derive classification from client headers, URLs, or editable descriptions.
CRITICAL_ACTIONS = {
    'products': frozenset({'SET_PRICE', 'SET_STATUS'}),
    'inventory': frozenset({'ADJUST_STOCK', 'DISPOSE_INSPECTED_RETURN'}),
    'orders': frozenset({'CANCEL_UNPACKED_COD', 'CANCEL_UNPACKED_PAID', 'CANCEL_PACKED_COD', 'CANCEL_PACKED_PAID'}),
    'returns': frozenset({'AUTHORIZE_REPLACEMENT', 'AUTHORIZE_RETURN_REFUND'}),
    'coupons': frozenset({'CREATE', 'UPDATE_DETAILS', 'SET_STATUS'}),
    'banners': frozenset({'DELETE_BANNER'}),
    'communications': frozenset({'PUBLISH_COMMUNICATION'}),
    'storefrontSettings': frozenset({'PUBLISH_STOREFRONT_SETTINGS'}),
}


def is_critical_execution(module, action, stage, decision):
    return stage == 'APPROVER' and decision == 'approve' and action in CRITICAL_ACTIONS.get(module, ())


def bulk_quota_ceiling(request, actor=None):
    actor = actor if actor is not None else request.user
    if not settings.ACTION_QUOTA_ENABLED or not is_quota_actor(actor):
        return None
    action = request_action(request)
    if not action:
        raise QuotaUnavailable()
    return min(_limits(action, actor.action_quota_limit))


def validate_bulk_size(request, count, *, actor=None):
    ceiling = bulk_quota_ceiling(request, actor)
    if ceiling is None:
        return
    if type(count) is not int or count < 1:
        raise ValidationError('A bulk operation requires at least one record.')
    if count > ceiling:
        raise ValidationError(f'Batch exceeds your maximum of {ceiling} records per rolling hour. Split it into smaller requests.')


def reserve_bulk_units(request, count, *, actor=None):
    """The normal DRF throttle already reserved one unit for this HTTP attempt.

    Charge N-1 additional units atomically against the same global/action keys.
    A batch too large even in an empty window must be split, not retried forever.
    Call only from quota-covered staff write paths before any business mutation.
    """
    actor = actor if actor is not None else request.user
    if not settings.ACTION_QUOTA_ENABLED or not is_quota_actor(actor):
        return
    validate_bulk_size(request, count, actor=actor)
    action = request_action(request)
    if count == 1:
        return
    result = quota_snapshot(actor.pk, action, cost=count-1, user_limit=actor.action_quota_limit)
    if not result['allowed']:
        logger.warning('Bulk quota exhausted user_id=%s organization_id=%s action=%s records=%s',
                       actor.pk, actor.organization_id, action, count)
        # A new request will also need its first unit; inspect that full cost.
        retry = quota_snapshot(actor.pk, action, cost=count, user_limit=actor.action_quota_limit, reserve=False)
        raise StaffQuotaExceeded(wait=max(1, retry['retry_after']), detail='Hourly record quota reached. No bulk changes were applied.')


def reserve_critical_execution(actor, module, action, stage, decision):
    if (not settings.ACTION_QUOTA_ENABLED or not is_quota_actor(actor)
            or not is_critical_execution(module, action, stage, decision)):
        return
    result = quota_snapshot(actor.pk, cost=1, user_limit=actor.action_quota_limit, critical=True)
    if not result['allowed']:
        logger.warning('Critical approval quota exhausted user_id=%s organization_id=%s module=%s action=%s',
                       actor.pk, actor.organization_id, module, action)
        raise StaffQuotaExceeded(wait=max(1, result['retry_after']), detail='Hourly critical approval limit reached. No approval was applied.')
