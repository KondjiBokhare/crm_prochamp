"""Secure checkout: allocate sellable stock, never pretend to verify payment.

Lock order: organization -> allocation/order -> products by PK -> coupon.
HELD is a local unpaid reservation only. No gateway request is made here.
"""
import hashlib
import json
import uuid
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import APIException, ValidationError

from accounts.models import Organization
from .business_approvals import StrictSerializer
from .models import CheckoutAllocation as Allocation, CheckoutAllocationLine, DiscountCoupon, Order, Product, StockMovement, AuditLog
from .storefront_utils import invalidate_storefront_cache


class CheckoutConflict(APIException):
    status_code = 409
    default_detail = 'Checkout state changed. Refresh and try again.'


class CheckoutUnavailable(APIException):
    status_code = 503
    default_detail = 'Secure checkout is not enabled.'


class CheckoutLine(StrictSerializer):
    id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    quantity = serializers.IntegerField(min_value=1, max_value=100)

    def to_internal_value(self, data):
        # Do not silently coerce booleans, floating-point quantities or IDs.
        if isinstance(data, dict) and any(type(data.get(k)) is not int for k in ('id', 'quantity')):
            raise ValidationError({'items': 'Product IDs and quantities must be integers.'})
        return super().to_internal_value(data)


class CheckoutAddress(StrictSerializer):
    name = serializers.CharField(max_length=150)
    phone = serializers.CharField(max_length=30)
    line = serializers.CharField(max_length=250)
    city = serializers.CharField(max_length=140)
    type = serializers.CharField(max_length=40, required=False, allow_blank=True, default='Home')
    line2 = serializers.CharField(max_length=250, required=False, allow_blank=True, default='')
    state = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')
    postal_code = serializers.CharField(max_length=20, required=False, allow_blank=True, default='')
    country = serializers.CharField(max_length=100, required=False, allow_blank=True, default='')


class CheckoutInput(StrictSerializer):
    items = CheckoutLine(many=True, min_length=1, max_length=50)
    address = CheckoutAddress()
    payment_method = serializers.ChoiceField(choices=('Cash on Delivery', 'UPI', 'Credit / Debit Card'))
    coupon_code = serializers.CharField(max_length=32, required=False, allow_blank=True, default='')
    expected_total = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.00'))

    def validate(self, data):
        ids = [r['id'] for r in data['items']]
        if len(set(ids)) != len(ids):
            raise ValidationError({'items': 'Duplicate product in checkout.'})
        data['items'] = sorted(data['items'], key=lambda r: r['id'])
        data['coupon_code'] = data['coupon_code'].upper()
        return data


def validate_checkout(request):
    if not (getattr(settings, 'SECURE_CHECKOUT_ENABLED', False) and connection.vendor == 'postgresql'
            and getattr(settings, 'PRODUCT_CREATE_APPROVAL_REQUIRED', False)
            and getattr(settings, 'COUPON_APPROVAL_REQUIRED', False)):
        raise CheckoutUnavailable('Secure checkout requires PostgreSQL and enabled product/inventory and coupon approval policies.')
    serializer = CheckoutInput(data=request.data)
    serializer.is_valid(raise_exception=True)
    data = dict(serializer.validated_data)
    try:
        key = uuid.UUID(request.headers.get('Idempotency-Key', ''))
        if key.version != 4:
            raise ValueError()
    except (ValueError, TypeError, AttributeError):
        raise ValidationError({'idempotency_key': 'A UUIDv4 Idempotency-Key header is required.'})
    digest = hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':'), default=str).encode()).hexdigest()
    return data, key, digest


def lookup_replay(org, user, key, digest):
    existing = Allocation.objects.filter(organization=org, actor=user, key=key).select_related('order').first()
    if existing and existing.fingerprint != digest:
        raise CheckoutConflict('This request identity belongs to a different checkout. Use a new identity.')
    return existing


def check_new_checkout(org, user, method):
    from . import razorpay_demo_scope as demo
    if not demo.organization_allowed(org.pk) or not demo.checkout_allowed(user):
        raise CheckoutUnavailable('This demo storefront accepts orders only from authorized test customers.')
    now = timezone.now()
    # A bounded local anti-hoarding policy; not a complete public abuse defence.
    if Allocation.objects.filter(organization=org, actor=user, created_at__gte=now-timedelta(hours=1)).count() >= 10:
        raise CheckoutConflict('Checkout limit reached: 10 new orders per hour.')
    online = method != 'Cash on Delivery'
    if online:
        from .razorpay_service import enabled
        if not (enabled() or (settings.DEBUG and getattr(settings, 'CHECKOUT_RESERVATION_TEST_MODE', False))):
            raise CheckoutUnavailable('Online payments are unavailable until the gateway is connected. Use Cash on Delivery.')
        if Allocation.objects.filter(organization=org, actor=user, state=Allocation.State.HELD).exists():
            raise CheckoutConflict('An unpaid reservation already exists. Resume or check the existing order in My Orders.')
    return online


def allocate_stock(order, user, products, lines, coupon, key, digest, online):
    """Caller owns the organization and product/coupon locks and atomic transaction."""
    record = Allocation.objects.create(organization=order.organization, actor=user, order=order, coupon=coupon,
        key=key, fingerprint=digest, state=Allocation.State.HELD if online else Allocation.State.COMMITTED,
        expires_at=timezone.now()+timedelta(minutes=15) if online and order.crm_data.get('paymentStatus') == 'Unpaid — local reservation test' else None)
    for line in lines:
        product = products[line['id']]
        qty = line['quantity']
        before = product.stock
        if before < qty:
            raise CheckoutConflict('Stock changed. Refresh your cart.')
        product.stock = before - qty
        product.save(update_fields=['stock', 'updated_at'])
        CheckoutAllocationLine.objects.create(allocation=record, product=product, quantity=qty)
        StockMovement.objects.create(organization=order.organization, product=product, actor=user,
            movement_type=StockMovement.MovementType.CHECKOUT_HOLD if online else StockMovement.MovementType.CHECKOUT_COD,
            quantity_delta=-qty, stock_before=before, stock_after=product.stock,
            reason=f'Checkout {order.order_number}; allocation {record.pk}.')
    if coupon is not None:
        coupon.used_count += 1
        coupon.save(update_fields=['used_count', 'updated_at'])
    transaction.on_commit(lambda: invalidate_storefront_cache(order.organization_id), robust=True)
    return record


@transaction.atomic
def release_expired_reservation(org_id, allocation_id):
    """Release only unpaid checkout holds. Never reuse for a live gateway without reconciliation."""
    org = Organization.objects.select_for_update().get(pk=org_id)
    record = Allocation.objects.select_for_update().filter(pk=allocation_id, organization=org,
        state=Allocation.State.HELD, expires_at__lte=timezone.now()).first()
    if not record:
        return False
    order = Order.objects.select_for_update().get(pk=record.order_id, organization=org)
    if (order.status != Order.OrderStatus.PENDING or order.crm_data.get('paymentStatus') != 'Unpaid — local reservation test'
            or hasattr(record, 'razorpay_attempt')):
        raise CheckoutConflict('Reservation requires manual reconciliation; no stock released.')
    return _release_locked(org, record, order)


@transaction.atomic
def release_unstarted_gateway_reservation(org_id, allocation_id):
    """Only an old hold with NO durable creation claim can be safely released."""
    org = Organization.objects.select_for_update().get(pk=org_id)
    record = Allocation.objects.select_for_update().filter(pk=allocation_id, organization=org,
        state=Allocation.State.HELD, expires_at__isnull=True,
        created_at__lte=timezone.now()-timedelta(minutes=15)).first()
    if not record:
        return False
    order = Order.objects.select_for_update().get(pk=record.order_id, organization=org)
    if (order.status != Order.OrderStatus.PENDING
            or order.crm_data.get('paymentStatus') != 'Unpaid — Razorpay test reservation'
            or hasattr(record, 'razorpay_attempt')):
        return False
    return _release_locked(org, record, order)


def _release_locked(org, record, order):
    org_id = org.pk
    lines = list(record.lines.order_by('product_id'))
    products = {p.pk: p for p in Product.objects.select_for_update().filter(organization=org, pk__in=[l.product_id for l in lines]).order_by('pk')}
    if len(products) != len(lines) or not lines:
        raise CheckoutConflict('Reservation line mismatch; no stock released.')
    for line in lines:
        product = products[line.product_id]
        before = product.stock
        product.stock += line.quantity
        product.save(update_fields=['stock', 'updated_at'])
        StockMovement.objects.create(organization=org, product=product, movement_type=StockMovement.MovementType.CHECKOUT_RELEASE,
            quantity_delta=line.quantity, stock_before=before, stock_after=product.stock, reason=f'Expired unpaid test reservation {order.order_number}.')
    if record.coupon_id:
        coupon = DiscountCoupon.objects.select_for_update().get(pk=record.coupon_id, organization=org)
        if coupon.used_count < 1:
            raise CheckoutConflict('Coupon counter mismatch; no stock released.')
        coupon.used_count -= 1
        coupon.save(update_fields=['used_count', 'updated_at'])
    record.state = Allocation.State.RELEASED
    record.save(update_fields=['state', 'updated_at'])
    order.status = Order.OrderStatus.CANCELLED
    order.crm_data = {**order.crm_data, 'paymentStatus': 'Expired — no payment processed'}
    order.save(update_fields=['status', 'crm_data', 'updated_at'])
    AuditLog.objects.create(organization=org, action='UPDATE', entity_type='Order', entity_id=str(order.pk),
        description=f'Expired unpaid test reservation released: {order.order_number}.')
    transaction.on_commit(lambda: invalidate_storefront_cache(org_id), robust=True)
    return True


def protect_storefront_order(order):
    """Until fulfillment/cancellation approvals exist, do not allow legacy staff mutations."""
    details = order.crm_data if isinstance(order.crm_data, dict) else {}
    if order.source_user_id or details.get('source') in ('storefront-api', 'legacy-browser-demo', 'secure-checkout-v1', 'secure-replacement-v1') or hasattr(order, 'checkout_allocation'):
        raise CheckoutConflict('Storefront order changes require the upcoming authorized fulfillment/cancellation workflow.')
