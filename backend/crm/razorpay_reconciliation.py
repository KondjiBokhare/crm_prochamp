"""Local test-only durable webhook intake and bounded reconciliation worker."""
import hashlib
import hmac
import json
import re
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import RequestDataTooBig
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from rest_framework.exceptions import APIException

from . import razorpay_service as gateway
from . import razorpay_demo_scope as demo
from .checkout_service import CheckoutConflict, release_unstarted_gateway_reservation
from .models import CheckoutAllocation as Allocation, RazorpayAttempt as Attempt, RazorpayWebhookReceipt as Receipt

MAX_BODY = 128 * 1024
REFUND_EVENTS = {'refund.created', 'refund.processed', 'refund.failed'}
EVENTS = {'payment.captured', 'order.paid'} | REFUND_EVENTS


def webhook_enabled():
    secret = getattr(settings, 'RAZORPAY_WEBHOOK_SECRET', '')
    return (gateway.enabled() and getattr(settings, 'RAZORPAY_WEBHOOK_ENABLED', False)
            and len(secret) >= 32 and secret != settings.RAZORPAY_KEY_SECRET)


def valid_id(value, prefix):
    return isinstance(value, str) and re.fullmatch(prefix + r'_[A-Za-z0-9]{1,64}', value) is not None


@csrf_exempt
@require_POST
def webhook(request):
    # No customer JWT or CSRF token: provider authenticity is raw-body HMAC.
    # No provider HTTP request in the acknowledgement path.
    if not webhook_enabled():
        return JsonResponse({'error': 'Webhook unavailable'}, status=503)
    try:
        length = int(request.META.get('CONTENT_LENGTH') or '0')
        if length < 0 or length > MAX_BODY:
            return JsonResponse({'error': 'Payload too large'}, status=413)
        body = request.body
    except (ValueError, RequestDataTooBig):
        return JsonResponse({'error': 'Invalid payload'}, status=400)
    if len(body) > MAX_BODY:
        return JsonResponse({'error': 'Payload too large'}, status=413)
    supplied = request.headers.get('X-Razorpay-Signature', '')
    expected = hmac.new(settings.RAZORPAY_WEBHOOK_SECRET.encode(), body, hashlib.sha256).hexdigest()
    if not re.fullmatch(r'[0-9a-f]{64}', supplied) or not hmac.compare_digest(expected, supplied):
        return JsonResponse({'error': 'Invalid signature'}, status=403)
    event_id = request.headers.get('X-Razorpay-Event-Id', '')
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,128}', event_id):
        return JsonResponse({'error': 'Invalid event identity'}, status=400)
    try:
        data = json.loads(body)
        event = data['event']
        if not isinstance(event, str):
            raise ValueError()
        if event not in EVENTS:
            # Failed/authorized are never a proof of terminal non-payment.
            return JsonResponse({'accepted': True, 'ignored': True})
        refund_id = ''
        if event in REFUND_EVENTS:
            refund = data['payload']['refund']['entity']
            refund_id, payment_id = refund['id'], refund['payment_id']
            order_id = ''  # Refund identity is linked through authenticated payment evidence.
            if not valid_id(refund_id, 'rfnd') or not valid_id(payment_id, 'pay'):
                raise ValueError()
        else:
            payment = data['payload']['payment']['entity']
            order_id, payment_id = payment['order_id'], payment['id']
            if not valid_id(order_id, 'order') or not valid_id(payment_id, 'pay'):
                raise ValueError()
    except (KeyError, TypeError, ValueError, RecursionError):
        return JsonResponse({'error': 'Invalid event payload'}, status=400)
    if demo.active():
        attempts = demo.allocations(Attempt.objects.filter(key_id=settings.RAZORPAY_KEY_ID), 'allocation__')
        known = attempts.filter(gateway_payment_id=payment_id) if event in REFUND_EVENTS else attempts.filter(gateway_order_id=order_id)
        if not known.exists():
            return JsonResponse({'accepted': True, 'ignored': True})
    digest = hashlib.sha256(body).hexdigest()
    try:
        with transaction.atomic():
            previous = Receipt.objects.filter(event_id=event_id).first()
            if previous and previous.body_digest != digest:
                return JsonResponse({'error': 'Event identity conflict'}, status=409)
            # Body digest also prevents replay with an altered unsigned event-id header.
            Receipt.objects.get_or_create(body_digest=digest, defaults={
                'event_id': event_id, 'key_id': settings.RAZORPAY_KEY_ID, 'event_type': event,
                'gateway_order_id': order_id, 'gateway_payment_id': payment_id, 'gateway_refund_id': refund_id})
    except IntegrityError:
        if not Receipt.objects.filter(body_digest=digest).exists():
            return JsonResponse({'error': 'Event identity conflict'}, status=409)
    return JsonResponse({'accepted': True})


def scoped_receipts(queryset):
    if demo.active():
        attempts = demo.allocations(Attempt.objects.filter(key_id=settings.RAZORPAY_KEY_ID), 'allocation__')
        queryset = queryset.filter(key_id=settings.RAZORPAY_KEY_ID).filter(
            Q(event_type__in=EVENTS - REFUND_EVENTS, gateway_order_id__in=attempts.exclude(gateway_order_id='').values('gateway_order_id'))
            | Q(event_type__in=REFUND_EVENTS, gateway_payment_id__in=attempts.exclude(gateway_payment_id='').values('gateway_payment_id')))
    return queryset


def process_receipt(pk):
    now = timezone.now()
    # Claim for 2 minutes, but don't hold a DB transaction over network IO.
    if not scoped_receipts(Receipt.objects.filter(pk=pk, state='PENDING', next_attempt_at__lte=now)).update(
            attempts=F('attempts')+1, next_attempt_at=now+timedelta(minutes=2)):
        return False
    receipt = Receipt.objects.get(pk=pk)
    try:
        if receipt.event_type in REFUND_EVENTS:
            if not process_refund_receipt(receipt):
                if receipt.attempts >= 20:
                    Receipt.objects.filter(pk=pk,state='PENDING',attempts=receipt.attempts).update(state='REVIEW')
                return False
            Receipt.objects.filter(pk=pk,state='PENDING').update(state='DONE')
            return True
        attempt = demo.allocations(Attempt.objects.filter(gateway_order_id=receipt.gateway_order_id,
            key_id=receipt.key_id), 'allocation__').select_related('allocation').first()
        if not attempt or receipt.key_id != settings.RAZORPAY_KEY_ID:
            raise CheckoutConflict('Unknown gateway order')
        if attempt.state == Attempt.State.PAID:
            if attempt.gateway_payment_id != receipt.gateway_payment_id:
                raise CheckoutConflict('Different capture requires review')
        else:
            # Signed event is a signal only; authenticated fetch is payment truth.
            remote = gateway.gateway('GET', f'payments/{receipt.gateway_payment_id}')
            gateway.validate_capture(attempt, remote, receipt.gateway_payment_id)
            gateway.commit_capture(attempt.allocation, remote, receipt.gateway_payment_id)
    except APIException:
        if receipt.attempts >= 20:
            Receipt.objects.filter(pk=pk, state='PENDING', attempts=receipt.attempts).update(state='REVIEW')
        return False
    Receipt.objects.filter(pk=pk, state='PENDING').update(state='DONE')
    return True


def reconcile_batch(limit=10):
    """One bounded pass; no new gateway orders, charges, captures or refunds."""
    gateway.require_enabled()
    now = timezone.now()
    counts = {'events': 0, 'paid': 0, 'released': 0, 'deferred': 0}
    for pk in list(scoped_receipts(Receipt.objects.filter(state='PENDING', next_attempt_at__lte=now,
            key_id=settings.RAZORPAY_KEY_ID)).order_by('next_attempt_at', 'pk').values_list('pk', flat=True)[:limit]):
        if process_receipt(pk):
            counts['events'] += 1
        else:
            counts['deferred'] += 1
    due = Q(last_checked_at__isnull=True) | Q(last_checked_at__lte=now-timedelta(minutes=2))
    ready = demo.allocations(Attempt.objects.filter(due, state=Attempt.State.READY, key_id=settings.RAZORPAY_KEY_ID), 'allocation__')
    for pk in list(ready.order_by(F('last_checked_at').asc(nulls_first=True), 'pk').values_list('pk', flat=True)[:limit]):
        if not ready.filter(pk=pk).update(last_checked_at=timezone.now()):
            continue
        attempt = Attempt.objects.select_related('allocation', 'allocation__order').get(pk=pk)
        try:
            if gateway.reconcile_payment(attempt.allocation)['paid']:
                counts['paid'] += 1
            else:
                counts['deferred'] += 1
        except APIException:
            counts['deferred'] += 1
    unstarted = demo.allocations(Allocation.objects.filter(state=Allocation.State.HELD, expires_at__isnull=True,
        created_at__lte=now-timedelta(minutes=15), razorpay_attempt__isnull=True,
        order__status='PENDING', order__crm_data__paymentStatus='Unpaid — Razorpay test reservation'))
    for org, pk in list(unstarted.order_by('created_at', 'pk').values_list('organization_id', 'pk')[:limit]):
        try:
            counts['released'] += int(release_unstarted_gateway_reservation(org, pk))
        except APIException:
            counts['deferred'] += 1
    return counts


def process_refund_receipt(receipt):
    """Signed event is a hint only. Never submit a refund from a webhook."""
    from .models import RazorpayRefund as Refund
    from .razorpay_refunds import require_recovery, find_remote, finish, validate_refund
    from .business_approvals import ApprovalConflict
    if receipt.key_id != settings.RAZORPAY_KEY_ID:
        raise CheckoutConflict('Gateway account mismatch.')
    row = demo.allocations(Refund.objects.filter(attempt__gateway_payment_id=receipt.gateway_payment_id,
        attempt__key_id=receipt.key_id), 'attempt__allocation__').select_related('attempt').first()
    if row is None:
        # Provider auto-refund or external refund, not an authorized local operation.
        raise CheckoutConflict('Unknown local refund.')
    require_recovery(row)
    if row.state == Refund.State.PROCESSED:
        return row.gateway_refund_id == receipt.gateway_refund_id
    if row.state not in (Refund.State.CREATING, Refund.State.PENDING):
        return False
    remote = find_remote(row)
    if remote is None or remote.get('id') != receipt.gateway_refund_id:
        return False
    validate_refund(row, remote)
    try:
        finish(row.pk, remote)
    except (CheckoutConflict, ApprovalConflict):
        Refund.objects.filter(pk=row.pk,state__in=['CREATING','PENDING']).update(state='REVIEW',last_diagnostic='EVIDENCE_REVIEW')
        raise
    # A created event can be acknowledged once pending identity is verified; a
    # processed/failed event whose summary still lags stays eligible for reads.
    state = Refund.objects.values_list('state',flat=True).get(pk=row.pk)
    return state == Refund.State.PROCESSED or (state == Refund.State.PENDING and receipt.event_type == 'refund.created')
