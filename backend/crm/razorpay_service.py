"""Test-mode gateway adapter. Never release an exposed gateway order on timeout."""
import hashlib
import hmac
import re
from datetime import timedelta

import requests
from django.conf import settings
from django.db import connection, transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from config.razorpay_staging import staging_mode_allowed
from config.razorpay_demo import demo_mode_allowed
from . import razorpay_demo_scope as demo
from accounts.models import Organization
from .business_approvals import StrictSerializer
from .checkout_service import CheckoutConflict, CheckoutUnavailable
from .models import AuditLog, CheckoutAllocation as Allocation, Order, RazorpayAttempt
from .storefront_account_views import IsStorefrontCustomer, _storefront_customer_context, _storefront_order_payload


def enabled():
    return bool(((settings.DEBUG and not getattr(settings, 'RAZORPAY_STAGING_ENABLED', False) and not demo.active()) or staging_mode_allowed(settings) or demo_mode_allowed(settings)) and connection.vendor == 'postgresql'
        and getattr(settings, 'RAZORPAY_TEST_ENABLED', False)
        and getattr(settings, 'SECURE_CHECKOUT_ENABLED', False)
        and getattr(settings, 'PRODUCT_CREATE_APPROVAL_REQUIRED', False)
        and getattr(settings, 'COUPON_APPROVAL_REQUIRED', False)
        and getattr(settings, 'RAZORPAY_KEY_ID', '').startswith('rzp_test_')
        and getattr(settings, 'RAZORPAY_KEY_SECRET', ''))


def require_enabled():
    if not enabled():
        raise CheckoutUnavailable('Razorpay Test Mode is unavailable.')


class GatewayUnavailable(CheckoutUnavailable):
    """Internal classification only; the HTTP error response remains generic."""
    def __init__(self, diagnostic):
        self.diagnostic = diagnostic
        super().__init__('Gateway result uncertain. Order remains reserved; do not pay a new order.')


def gateway(method, path, body=None, *, refund_idempotency=None):
    # Never persist or return raw provider bodies, credentials, URLs or customer data.
    kwargs = {}
    if refund_idempotency is not None:
        if (method != 'POST' or not re.fullmatch(r'payments/pay_[A-Za-z0-9]{1,64}/refund', path)
                or not re.fullmatch(r'[A-Za-z0-9_-]{10,64}', refund_idempotency)):
            raise ValueError('Invalid refund idempotency configuration')
        kwargs['headers'] = {'X-Refund-Idempotency': refund_idempotency}
    try:
        response = requests.request(method, 'https://api.razorpay.com/v1/'+path,
            auth=(settings.RAZORPAY_KEY_ID, settings.RAZORPAY_KEY_SECRET), json=body,
            timeout=(5, 15), allow_redirects=False, **kwargs)
    except requests.Timeout:
        raise GatewayUnavailable('NETWORK_TIMEOUT') from None
    except requests.RequestException:
        raise GatewayUnavailable('NETWORK_ERROR') from None
    if not 200 <= response.status_code < 300:
        # Only allowlisted classifications from provider error metadata.
        reason = ''
        try:
            error = response.json().get('error', {})
            raw = error.get('reason')
            if raw in ('input_validation_failed', 'insufficient_balance', 'payment_method_not_supported',
                       'refund_not_allowed', 'authentication_failed'):
                reason = ':' + raw
        except (ValueError, AttributeError, TypeError):
            pass
        raise GatewayUnavailable(f'HTTP_{response.status_code}{reason}')
    try:
        result = response.json()
        if not isinstance(result, dict):
            raise ValueError()
        return result
    except ValueError:
        raise GatewayUnavailable('INVALID_RESPONSE') from None


def owned_allocation(request, number):
    org, _ = _storefront_customer_context(request)
    return get_object_or_404(demo.allocations(Allocation.objects.select_related('order')), organization=org,
        actor=request.user, order__source_user=request.user, order__organization=org, order__order_number=number)


def locked_allocation(record):
    demo.require_allocation(record)
    Organization.objects.select_for_update().get(pk=record.organization_id)
    allocation = Allocation.objects.select_for_update().get(pk=record.pk, organization_id=record.organization_id, actor_id=record.actor_id)
    order = Order.objects.select_for_update().get(pk=allocation.order_id, organization_id=record.organization_id, source_user_id=record.actor_id)
    return allocation, order


def check_hold(allocation, order):
    if (allocation.state != Allocation.State.HELD or order.status != Order.OrderStatus.PENDING
            or order.crm_data.get('paymentStatus') != 'Unpaid — Razorpay test reservation'
            or allocation.expires_at is not None):
        raise CheckoutConflict('This order is not an eligible gateway reservation.')


def paise(order):
    amount = int(order.amount * 100)
    if not 100 <= amount <= 10000000:
        raise CheckoutConflict('Test payment must be between ₹1 and ₹1,00,000.')
    return amount


def payment_config(attempt):
    return {'key': settings.RAZORPAY_KEY_ID, 'order_id': attempt.gateway_order_id,
            'amount': attempt.amount, 'currency': 'INR'}


def start_payment(record):
    demo.require_allocation(record)
    if demo.active() and not demo.customer_allowed(record.actor):
        raise CheckoutConflict('Only authorized demo customers may start a test payment.')
    # Persist the creation claim BEFORE external I/O. A timeout or process crash cannot
    # cause a second remote order; operator reconciliation is needed for ambiguous creates.
    with transaction.atomic():
        allocation, order = locked_allocation(record)
        existing = RazorpayAttempt.objects.filter(allocation=allocation).first()
        if existing and existing.state == RazorpayAttempt.State.PAID:
            if allocation.state != Allocation.State.COMMITTED or order.status != Order.OrderStatus.CONFIRMED:
                raise CheckoutConflict('Paid order state requires reconciliation.')
            return {'order': _storefront_order_payload(order), 'paid': True}
        check_hold(allocation, order)
        if existing:
            if existing.state == RazorpayAttempt.State.READY:
                if existing.key_id != settings.RAZORPAY_KEY_ID:
                    raise CheckoutConflict('Gateway account changed; reconciliation required.')
                return {'checkout': payment_config(existing)}
            raise CheckoutConflict('Gateway creation is unresolved. Contact support; no second gateway order was created.')
        if allocation.created_at <= timezone.now() - timedelta(minutes=15):
            raise CheckoutConflict('Unstarted reservation expired. Wait for reservation release.')
        attempt = RazorpayAttempt.objects.create(allocation=allocation, amount=paise(order),
            key_id=settings.RAZORPAY_KEY_ID, receipt=order.order_number, state=RazorpayAttempt.State.CREATING)
    remote = gateway('POST', 'orders', {'amount': attempt.amount, 'currency': 'INR',
        'receipt': attempt.receipt, 'partial_payment': False})
    remote_id = remote.get('id')
    if (not isinstance(remote_id, str) or not re.fullmatch(r'order_[A-Za-z0-9]{1,64}', remote_id)
        or remote.get('amount') != attempt.amount or remote.get('currency') != 'INR'
        or remote.get('receipt') != attempt.receipt or remote.get('status') != 'created'):
        raise CheckoutUnavailable('Gateway order could not be validated. Reservation remains held.')
    with transaction.atomic():
        allocation, order = locked_allocation(record)
        check_hold(allocation, order)
        attempt = RazorpayAttempt.objects.select_for_update().get(allocation=allocation, state=RazorpayAttempt.State.CREATING)
        attempt.gateway_order_id = remote_id
        attempt.state = RazorpayAttempt.State.READY
        attempt.save(update_fields=['gateway_order_id', 'state', 'updated_at'])
        return {'checkout': payment_config(attempt)}


def validate_capture(attempt, remote, payment_id):
    if (remote.get('id') != payment_id or remote.get('order_id') != attempt.gateway_order_id
        or remote.get('amount') != attempt.amount or remote.get('currency') != 'INR'
        or remote.get('status') != 'captured' or remote.get('captured') is not True
        or remote.get('amount_refunded') != 0):
        raise CheckoutConflict('Payment is not a verified full capture. Reservation remains held.')


def verify_payment(record, data):
    demo.require_allocation(record)
    attempt = get_object_or_404(RazorpayAttempt, allocation=record)
    payment_id = data['razorpay_payment_id']
    if (attempt.key_id != settings.RAZORPAY_KEY_ID or not attempt.gateway_order_id
            or data['razorpay_order_id'] != attempt.gateway_order_id):
        raise ValidationError({'payment': 'Gateway order mismatch.'})
    expected = hmac.new(settings.RAZORPAY_KEY_SECRET.encode(),
        f'{attempt.gateway_order_id}|{payment_id}'.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, data['razorpay_signature']):
        raise ValidationError({'payment': 'Invalid payment signature.'})
    if attempt.state == RazorpayAttempt.State.PAID:
        if attempt.gateway_payment_id != payment_id:
            raise CheckoutConflict('A different payment has already been recorded.')
        return _storefront_order_payload(Order.objects.get(pk=record.order_id))
    if attempt.state != RazorpayAttempt.State.READY:
        raise CheckoutConflict('Payment creation is unresolved.')
    remote = gateway('GET', f'payments/{payment_id}')
    validate_capture(attempt, remote, payment_id)
    return commit_capture(record, remote, payment_id)


def commit_capture(record, remote, payment_id):
    demo.require_allocation(record)
    with transaction.atomic():
        allocation, order = locked_allocation(record)
        attempt = RazorpayAttempt.objects.select_for_update().get(allocation=allocation)
        if attempt.state == RazorpayAttempt.State.PAID:
            if attempt.gateway_payment_id != payment_id:
                raise CheckoutConflict('A different payment has already been recorded.')
            return _storefront_order_payload(order)
        check_hold(allocation, order)
        if (attempt.state != RazorpayAttempt.State.READY or attempt.amount != paise(order)
                or attempt.key_id != settings.RAZORPAY_KEY_ID):
            raise CheckoutConflict('Gateway state changed.')
        validate_capture(attempt, remote, payment_id)
        if RazorpayAttempt.objects.exclude(pk=attempt.pk).filter(gateway_payment_id=payment_id).exists():
            raise CheckoutConflict('Payment is already linked to another order.')
        attempt.gateway_payment_id = payment_id
        attempt.state = RazorpayAttempt.State.PAID
        attempt.save(update_fields=['gateway_payment_id', 'state', 'updated_at'])
        allocation.state = Allocation.State.COMMITTED
        allocation.save(update_fields=['state', 'updated_at'])
        order.status = Order.OrderStatus.CONFIRMED
        order.crm_data = {**order.crm_data, 'paymentStatus': 'Paid — Razorpay Test Mode',
            'paymentProvider': 'Razorpay', 'paymentTestMode': True}
        order.save(update_fields=['status', 'crm_data', 'updated_at'])
        AuditLog.objects.create(organization_id=allocation.organization_id, user_id=allocation.actor_id,
            action='UPDATE', entity_type='Order', entity_id=str(order.pk),
            description=f'Razorpay test capture verified for {order.order_number}; payment {payment_id}.')
        return _storefront_order_payload(order)


class VerifyInput(StrictSerializer):
    razorpay_order_id = serializers.RegexField(r'\Aorder_[A-Za-z0-9]{1,64}\Z')
    razorpay_payment_id = serializers.RegexField(r'\Apay_[A-Za-z0-9]{1,64}\Z')
    razorpay_signature = serializers.RegexField(r'\A[0-9a-f]{64}\Z')


class RazorpayCapabilityView(APIView):
    permission_classes = [IsStorefrontCustomer]

    def get(self, request):
        return Response({'test_enabled': enabled() and demo.checkout_allowed(request.user),
                         'demo_mode': demo.active(), 'checkout_allowed': demo.checkout_allowed(request.user)})


class RazorpayStartView(APIView):
    permission_classes = [IsStorefrontCustomer]

    def post(self, request, order_number):
        require_enabled()
        if request.data != {}:
            raise ValidationError({'payment': 'No client payment parameters are accepted.'})
        return Response(start_payment(owned_allocation(request, order_number)))


class RazorpayVerifyView(APIView):
    permission_classes = [IsStorefrontCustomer]

    def post(self, request, order_number):
        require_enabled()
        serializer = VerifyInput(data=request.data)
        serializer.is_valid(raise_exception=True)
        return Response(verify_payment(owned_allocation(request, order_number), serializer.validated_data))


class RazorpayReconcileView(APIView):
    permission_classes = [IsStorefrontCustomer]

    def post(self, request, order_number):
        require_enabled()
        if request.data != {}:
            raise ValidationError({'payment': 'No client payment parameters are accepted.'})
        record = owned_allocation(request, order_number)
        return Response(reconcile_payment(record))


def reconcile_payment(record):
    """Shared trusted reconciliation for customer and local worker."""
    demo.require_allocation(record)
    attempt = get_object_or_404(RazorpayAttempt, allocation=record)
    if attempt.key_id != settings.RAZORPAY_KEY_ID or not attempt.gateway_order_id:
        raise CheckoutConflict('Gateway creation requires operator reconciliation.')
    if attempt.state == RazorpayAttempt.State.PAID:
        return {'paid': True, 'order': _storefront_order_payload(Order.objects.get(pk=record.order_id))}
    check_hold(record, record.order)
    result = gateway('GET', f'orders/{attempt.gateway_order_id}/payments')
    items = result.get('items')
    if not isinstance(items, list) or result.get('count') != len(items) or len(items) >= 10 or any(not isinstance(p, dict) for p in items):
        raise CheckoutConflict('Payment list requires operator reconciliation.')
    captured = [p for p in items if p.get('status') == 'captured']
    if len(captured) == 1:
        payment_id = captured[0].get('id')
        if not isinstance(payment_id, str) or not re.fullmatch(r'pay_[A-Za-z0-9]{1,64}', payment_id):
            raise CheckoutConflict('Gateway payment identity invalid.')
        remote = gateway('GET', f'payments/{payment_id}')
        validate_capture(attempt, remote, payment_id)
        return {'paid': True, 'order': commit_capture(record, remote, payment_id)}
    if captured or any(p.get('status') != 'failed' for p in items):
        raise CheckoutConflict('Payment is pending or uncertain; check status again, do not pay another order.')
    return {'paid': False}
