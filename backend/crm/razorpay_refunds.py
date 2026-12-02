"""Test-only cancellation and returned-item refunds; never retry an ambiguous POST.

The worker polls the authenticated API, not untrusted client or webhook fields.
Finalization requires independently fetched, matching processed refund evidence.
"""
import re
from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import APIException
from accounts.models import Organization
from . import razorpay_service as gateway
from .checkout_service import CheckoutConflict
from .models import RazorpayRefund as Refund, RazorpayAttempt, BusinessApprovalRequest as Approval
from .business_approvals import ApprovalConflict
from .order_fulfillment_approvals import REFUND_ACTIONS, PACKED_ACTIONS, refund_enabled, _cancellation_snapshot, _cancel_locked
from .storefront_utils import invalidate_storefront_cache


def validate_refund(row, remote):
    rid = remote.get('id')
    if (not isinstance(rid, str) or not re.fullmatch(r'rfnd_[A-Za-z0-9]{1,64}', rid)
            or (row.gateway_refund_id and rid != row.gateway_refund_id)
            or remote.get('payment_id') != row.attempt.gateway_payment_id
            or remote.get('amount') != row.amount or remote.get('currency') != 'INR'
            or remote.get('receipt') != row.receipt or remote.get('status') not in ('pending', 'processed', 'failed')):
        raise CheckoutConflict('Refund evidence mismatch.')
    return rid


def local_evidence(row):
    if row.return_item_id:
        from .returned_refunds import local_evidence as return_evidence
        return return_evidence(row)
    approval = row.approval
    attempt = row.attempt
    if (approval.status != Approval.Status.APPLIED or approval.action not in REFUND_ACTIONS or approval.module != 'orders'
            or approval.organization_id != attempt.allocation.organization_id or not approval.approver_id
            or len({approval.maker_id, approval.reviewer_id, approval.approver_id}) != 3 or not approval.reviewer_id
            or approval.result_id != attempt.allocation.order_id or row.amount != attempt.amount
            or attempt.key_id != settings.RAZORPAY_KEY_ID):
        raise CheckoutConflict('Authorized refund evidence requires review.')
    order, evidence = _cancellation_snapshot(approval.organization_id, approval.result_id, lock=True, paid=True, allow_refund=True, packed=approval.action in PACKED_ACTIONS)
    if approval.action in PACKED_ACTIONS:
        if approval.payload.get('all_items_saleable') is not True or not approval.payload.get('warehouse_reference'):
            raise CheckoutConflict('Warehouse attestation missing.')
        evidence.update(warehouse_reference=approval.payload['warehouse_reference'], all_items_saleable=True)
    if evidence != approval.payload or evidence['payment_attempt_id'] != attempt.pk:
        raise CheckoutConflict('Order evidence changed after refund authorization.')
    return order


def lock_row(pk):
    org_id = Refund.objects.values_list('attempt__allocation__organization_id', flat=True).get(pk=pk)
    org = Organization.objects.select_for_update().get(pk=org_id)
    return org, Refund.objects.select_for_update().get(pk=pk)


def preflight(row):
    payment = gateway.gateway('GET', f'payments/{row.attempt.gateway_payment_id}')
    gateway.validate_capture(row.attempt, payment, row.attempt.gateway_payment_id)


def find_remote(row):
    if row.gateway_refund_id:
        return gateway.gateway('GET', f'refunds/{row.gateway_refund_id}')
    data = gateway.gateway('GET', f'payments/{row.attempt.gateway_payment_id}/refunds?count=100')
    items = data.get('items')
    if not isinstance(items, list) or data.get('count') != len(items) or len(items) >= 100 or any(not isinstance(item, dict) for item in items):
        raise CheckoutConflict('Refund list requires operator review.')
    if not items:
        return None  # ambiguous creation stays held; never blindly retry
    if len(items) != 1:
        raise CheckoutConflict('Multiple refunds require operator review.')
    rid = validate_refund(row, items[0])
    return gateway.gateway('GET', f'refunds/{rid}')


def finish(pk, remote):
    # Validate the remotely processed refund and full payment refund before any local writes.
    row = Refund.objects.select_related('attempt').get(pk=pk)
    rid = validate_refund(row, remote)
    if remote['status'] == 'failed':
        raise CheckoutConflict('Gateway refund failed; no stock released.')
    if remote['status'] == 'pending':
        Refund.objects.filter(pk=pk, state__in=['CREATING','PENDING']).update(gateway_refund_id=rid, state='PENDING', updated_at=timezone.now())
        return False
    payment = gateway.gateway('GET', f'payments/{row.attempt.gateway_payment_id}')
    if (payment.get('id') != row.attempt.gateway_payment_id or payment.get('order_id') != row.attempt.gateway_order_id
            or payment.get('amount') != row.attempt.amount or payment.get('currency') != 'INR'
            or payment.get('amount_refunded') != row.amount or payment.get('refund_status') != ('full' if row.amount == row.attempt.amount else 'partial')
            or payment.get('status') not in (('captured','refunded') if row.amount == row.attempt.amount else ('captured',))):
        # Gateway's payment summary may lag. Keep held; retry reads later.
        return False
    with transaction.atomic():
        org, row = lock_row(pk)
        if row.state == Refund.State.PROCESSED:
            return False
        if row.state not in (Refund.State.CREATING, Refund.State.PENDING):
            return False
        validate_refund(row, remote)
        order = local_evidence(row)
        if row.return_item_id:
            from .returned_refunds import complete
            complete(row, org, order)
        else:
            _cancel_locked(row.approval, org, row.approval.approver, order, refund=row)
        row.gateway_refund_id, row.state = rid, Refund.State.PROCESSED
        row.save(update_fields=['gateway_refund_id','state','updated_at'])
        transaction.on_commit(lambda: invalidate_storefront_cache(org.pk), robust=True)
    return True


def process_refund(pk):
    if not refund_enabled():
        return False
    from .returned_refunds import enabled as return_refund_enabled
    if Refund.objects.filter(pk=pk,return_item__isnull=False).exists() and not return_refund_enabled():
        return False
    now = timezone.now()
    due = Refund.objects.filter(pk=pk, state__in=['QUEUED','CREATING','PENDING'], next_attempt_at__lte=now)
    if not due.update(next_attempt_at=now+timedelta(minutes=2)):
        return False
    row = Refund.objects.select_related('attempt').get(pk=pk)
    try:
        if row.state == Refund.State.QUEUED:
            preflight(row)  # read failure is safe to retry later
            with transaction.atomic():
                _, row = lock_row(pk)
                if row.state != Refund.State.QUEUED:
                    return False
                local_evidence(row)
                row.state = Refund.State.CREATING
                row.save(update_fields=['state','updated_at'])
            # Durable claim BEFORE network mutation. Never repeat this POST, even after timeout.
            remote = gateway.gateway('POST', f'payments/{row.attempt.gateway_payment_id}/refund',
                {'amount': row.amount, 'speed': 'normal', 'receipt': row.receipt})
            rid = validate_refund(row, remote)
            Refund.objects.filter(pk=pk, state='CREATING').update(gateway_refund_id=rid, state='PENDING', updated_at=timezone.now())
            remote = gateway.gateway('GET', f'refunds/{rid}')
        else:
            remote = find_remote(row)
            if remote is None:
                return False
        return finish(pk, remote)
    except (CheckoutConflict, ApprovalConflict):
        Refund.objects.filter(pk=pk, state__in=['QUEUED','CREATING','PENDING']).update(state='REVIEW', updated_at=timezone.now())
        return False
    except APIException:
        # Provider timeout: leave the claim and allocation intact; poll, never retry POST.
        return False


def reconcile_refunds(limit=10):
    if not refund_enabled():
        return {'refunds_completed':0,'refunds_deferred':0}
    counts = {'refunds_completed':0,'refunds_deferred':0}
    from .returned_refunds import enabled as return_refund_enabled
    due = Refund.objects.filter(state__in=['QUEUED','CREATING','PENDING'],attempt__key_id=settings.RAZORPAY_KEY_ID,next_attempt_at__lte=timezone.now())
    if not return_refund_enabled():
        due=due.filter(return_item__isnull=True)
    for pk in list(due.order_by('next_attempt_at','pk').values_list('pk',flat=True)[:limit]):
        counts['refunds_completed' if process_refund(pk) else 'refunds_deferred'] += 1
    return counts
