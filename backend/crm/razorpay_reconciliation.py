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
from .checkout_service import CheckoutConflict, release_unstarted_gateway_reservation
from .models import CheckoutAllocation as Allocation, RazorpayAttempt as Attempt, RazorpayWebhookReceipt as Receipt

MAX_BODY = 128 * 1024
EVENTS = {'payment.captured', 'order.paid'}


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
        payment = data['payload']['payment']['entity']
        order_id, payment_id = payment['order_id'], payment['id']
        if not valid_id(order_id, 'order') or not valid_id(payment_id, 'pay'):
            raise ValueError()
    except (KeyError, TypeError, ValueError, RecursionError):
        return JsonResponse({'error': 'Invalid event payload'}, status=400)
    digest = hashlib.sha256(body).hexdigest()
    try:
        with transaction.atomic():
            previous = Receipt.objects.filter(event_id=event_id).first()
            if previous and previous.body_digest != digest:
                return JsonResponse({'error': 'Event identity conflict'}, status=409)
            # Body digest also prevents replay with an altered unsigned event-id header.
            Receipt.objects.get_or_create(body_digest=digest, defaults={
                'event_id': event_id, 'key_id': settings.RAZORPAY_KEY_ID, 'event_type': event,
                'gateway_order_id': order_id, 'gateway_payment_id': payment_id})
    except IntegrityError:
        if not Receipt.objects.filter(body_digest=digest).exists():
            return JsonResponse({'error': 'Event identity conflict'}, status=409)
    return JsonResponse({'accepted': True})


def process_receipt(pk):
    now = timezone.now()
    # Claim for 2 minutes, but don't hold a DB transaction over network IO.
    if not Receipt.objects.filter(pk=pk, state='PENDING', next_attempt_at__lte=now).update(
            attempts=F('attempts')+1, next_attempt_at=now+timedelta(minutes=2)):
        return False
    receipt = Receipt.objects.get(pk=pk)
    try:
        attempt = Attempt.objects.filter(gateway_order_id=receipt.gateway_order_id,
            key_id=receipt.key_id).select_related('allocation').first()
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
    for pk in list(Receipt.objects.filter(state='PENDING', next_attempt_at__lte=now,
            key_id=settings.RAZORPAY_KEY_ID).order_by('next_attempt_at', 'pk').values_list('pk', flat=True)[:limit]):
        if process_receipt(pk):
            counts['events'] += 1
        else:
            counts['deferred'] += 1
    due = Q(last_checked_at__isnull=True) | Q(last_checked_at__lte=now-timedelta(minutes=2))
    ready = Attempt.objects.filter(due, state=Attempt.State.READY, key_id=settings.RAZORPAY_KEY_ID)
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
    unstarted = Allocation.objects.filter(state=Allocation.State.HELD, expires_at__isnull=True,
        created_at__lte=now-timedelta(minutes=15), razorpay_attempt__isnull=True,
        order__status='PENDING', order__crm_data__paymentStatus='Unpaid — Razorpay test reservation')
    for org, pk in list(unstarted.order_by('created_at', 'pk').values_list('organization_id', 'pk')[:limit]):
        try:
            counts['released'] += int(release_unstarted_gateway_reservation(org, pk))
        except APIException:
            counts['deferred'] += 1
    return counts
