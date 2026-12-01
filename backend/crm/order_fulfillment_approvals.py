"""Authorize preparation of a securely allocated storefront order, not shipment or payment."""
import hashlib
import json
from decimal import Decimal

from django.conf import settings
from django.db import connection
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.views import APIView
from accounts.permissions import HasCRMPagePermission
from .business_approvals import (ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalCapabilitiesView,
    CategoryApprovalView, StrictSerializer, _stage)
from .models import CheckoutAllocation as Allocation, Order, OrderActivityEvent, RazorpayAttempt, Product, DiscountCoupon, StockMovement
from .services import create_audit_log

POLICY = 'ORDER_FULFILLMENT_APPROVAL_REQUIRED'
ACTION = 'AUTHORIZE_FULFILLMENT'
CANCEL = 'CANCEL_UNPACKED_COD'
ACTIONS = (ACTION, CANCEL)


def enabled():
    return bool(getattr(settings, POLICY, False) and settings.SECURE_CHECKOUT_ENABLED and connection.vendor == 'postgresql')


class FulfillmentPayload(StrictSerializer):
    order_id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    expected_updated_at = serializers.DateTimeField()
    expected_fingerprint = serializers.RegexField(r"\A[0-9a-f]{64}\Z")

    def validate(self, attrs):
        attrs['expected_updated_at'] = attrs['expected_updated_at'].isoformat()
        return attrs


class SubmitFulfillment(StrictSerializer):
    action = serializers.ChoiceField(choices=ACTIONS, default=ACTION)
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)

    def validate(self, attrs):
        serializer = FulfillmentPayload(data=attrs['payload'])
        serializer.is_valid(raise_exception=True)
        attrs['payload'] = dict(serializer.validated_data)
        return attrs


def _snapshot(org_id, order_id, *, lock=False, expected_status=Order.OrderStatus.CONFIRMED, allow_shipment=False):
    # All mutation callers already own the tenant lock. Same order as payment reconciliation.
    allocations = Allocation.objects.filter(organization_id=org_id, order_id=order_id, state=Allocation.State.COMMITTED)
    orders = Order.objects.filter(organization_id=org_id, pk=order_id, status=expected_status)
    if lock:
        allocations, orders = allocations.select_for_update(), orders.select_for_update()
    allocation, order = allocations.first(), orders.first()
    if not allocation or not order or not order.source_user_id or allocation.actor_id != order.source_user_id:
        raise ApprovalConflict('Order is unavailable or has no confirmed committed checkout allocation.')
    d = order.crm_data
    if not isinstance(d, dict) or d.get('source') != 'secure-checkout-v1':
        raise ApprovalConflict('Legacy orders require reconciliation before fulfillment.')
    attempts = RazorpayAttempt.objects.filter(allocation=allocation)
    if lock:
        attempts = attempts.select_for_update()
    attempt = attempts.first()
    method = d.get('paymentMethod')
    if method == 'Cash on Delivery':
        if attempt or d.get('paymentStatus') != 'Pay on delivery':
            raise ApprovalConflict('COD payment evidence is inconsistent.')
        payment = 'COD — collection pending'
    elif (attempt and attempt.state == RazorpayAttempt.State.PAID and attempt.gateway_order_id
          and attempt.gateway_payment_id and attempt.key_id.startswith('rzp_test_') and attempt.amount == order.amount * Decimal(100)
          and d.get('paymentStatus') == 'Paid — Razorpay Test Mode'
          and d.get('paymentProvider') == 'Razorpay' and d.get('paymentTestMode') is True):
        payment = 'Verified Razorpay test capture'
    else:
        raise ApprovalConflict('Verified payment evidence is required.')
    address = d.get('address')
    items = d.get('items')
    if not isinstance(address, dict) or not all(isinstance(address.get(k), str) and address[k].strip() for k in ('name','phone','line','city')):
        raise ApprovalConflict('Delivery address is incomplete.')
    if not isinstance(items, list) or not 1 <= len(items) <= 50:
        raise ApprovalConflict('Order item evidence is incomplete.')
    lines = list(allocation.lines.order_by('product_id').values('product_id','quantity','product__organization_id'))
    if not lines or any(v['product__organization_id'] != org_id or v['quantity'] <= 0 for v in lines):
        raise ApprovalConflict('Allocation lines are inconsistent.')
    if any(not isinstance(v, dict) or type(v.get('id')) is not int or type(v.get('quantity')) is not int or v['quantity'] <= 0 for v in items):
        raise ApprovalConflict('Order item quantities are invalid.')
    if sorted((v['id'], v['quantity']) for v in items) != [(v['product_id'],v['quantity']) for v in lines]:
        raise ApprovalConflict('Order item quantities do not match allocation.')
    if (not allow_shipment and order.shipments.exists()) or order.return_requests.exists():
        raise ApprovalConflict('Existing shipment or return requires manual reconciliation.')
    # Avoid duplicating recipient name/phone/full address in approval history. Staff inspect
    # the address in the existing order detail; full immutable data is fingerprinted here.
    fingerprint = hashlib.sha256(json.dumps({'details':d,'amount':str(order.amount),'allocation':allocation.pk,
        'actor':allocation.actor_id,'customer':order.customer_id,'lines':lines,'payment':attempt.gateway_payment_id if attempt else None},
        sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()
    return order, {'order_id':order.pk,'expected_updated_at':order.updated_at.isoformat(),'order_number':order.order_number,
        'amount':str(order.amount),'payment':payment,'allocation_id':allocation.pk,'allocation_state':allocation.state,
        'city':str(address.get('city','')),'state':str(address.get('state','')),'postal_code':str(address.get('postal_code','')),
        'items':[{'id':v['id'],'name':str(v.get('name',''))[:180],'sku':str(v.get('sku',''))[:100],'quantity':v['quantity']} for v in items],
        'before':'CONFIRMED','after':'PROCESSING','fingerprint':fingerprint}


def _cancellation_snapshot(org_id, order_id, *, lock=False):
    # Only COD orders that have never acquired a shipment are supported here.
    # Captured/uncertain online payments require the separate refund workflow.
    status = Order.objects.filter(organization_id=org_id, pk=order_id).values_list('status', flat=True).first()
    if status not in (Order.OrderStatus.CONFIRMED, Order.OrderStatus.PROCESSING):
        raise ApprovalConflict('Order is not eligible for pre-packing cancellation.')
    order, evidence = _snapshot(org_id, order_id, lock=lock, expected_status=status)
    if order.crm_data.get('paymentMethod') != 'Cash on Delivery':
        raise ApprovalConflict('Online payments require refund reconciliation; no stock released.')
    record = Allocation.objects.get(pk=evidence['allocation_id'], organization_id=org_id)
    if record.expires_at is not None:
        raise ApprovalConflict('Unexpected allocation expiry; reconciliation required.')
    if record.coupon_id and not DiscountCoupon.objects.filter(pk=record.coupon_id, organization_id=org_id, used_count__gte=1).exists():
        raise ApprovalConflict('Coupon counter requires reconciliation.')
    evidence.update(before=status, after='CANCELLED', action=CANCEL, coupon_id=record.coupon_id,
                    restore_units=sum(item['quantity'] for item in evidence['items']))
    evidence['fingerprint'] = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()
    return order, evidence


def _cancel_locked(row, org, actor, order):
    # Called inside the approval engine's atomic transaction and tenant lock.
    record = Allocation.objects.select_for_update().get(pk=row.payload['allocation_id'], organization=org, order=order, state=Allocation.State.COMMITTED)
    lines = list(record.lines.order_by('product_id'))
    products = {p.pk: p for p in Product.objects.select_for_update().filter(organization=org, pk__in=[line.product_id for line in lines]).order_by('pk')}
    if not lines or len(products) != len(lines) or any(line.quantity <= 0 or products[line.product_id].stock + line.quantity > 1000000 for line in lines):
        raise ApprovalConflict('Stock restoration exceeds safe limits or allocation evidence is inconsistent.')
    coupon = None
    if record.coupon_id:
        coupon = DiscountCoupon.objects.select_for_update().filter(pk=record.coupon_id, organization=org).first()
        if not coupon or coupon.used_count < 1:
            raise ApprovalConflict('Coupon counter mismatch; no stock released.')
    for line in lines:
        product = products[line.product_id]
        before = product.stock
        product.stock += line.quantity
        product.save(update_fields=['stock', 'updated_at'])
        StockMovement.objects.create(organization=org, product=product, actor=actor,
            movement_type=StockMovement.MovementType.CHECKOUT_CANCEL, quantity_delta=line.quantity,
            stock_before=before, stock_after=product.stock,
            reason=f'Approved COD cancellation {order.order_number}; approval #{row.pk}.')
    if coupon:
        coupon.used_count -= 1
        coupon.save(update_fields=['used_count', 'updated_at'])
    record.state = Allocation.State.RELEASED
    record.save(update_fields=['state', 'updated_at'])
    before = order.status
    order.status = Order.OrderStatus.CANCELLED
    order.crm_data = {**order.crm_data, 'paymentStatus': 'Cancelled — no COD collection', 'cancellationApprovalId': row.pk}
    order.save(update_fields=['status', 'crm_data', 'updated_at'])
    OrderActivityEvent.objects.create(organization=org, order=order, event_type=OrderActivityEvent.EventType.STATUS,
        message='Pre-packing COD cancellation authorized; allocated stock restored.',
        metadata={'approval_id': row.pk, 'before': before, 'after': 'CANCELLED', 'restored_units': row.payload['restore_units']}, created_by=actor)
    from .views import _create_customer_order_notification
    _create_customer_order_notification(order, Order.OrderStatus.CANCELLED, created_by=actor)
    create_audit_log(org, actor, 'UPDATE', 'Order', order.pk, f'COD cancellation and stock restoration authorized through approval #{row.pk}.')
    return order.pk


class FulfillmentCapabilitiesView(CategoryApprovalCapabilitiesView):
    crm_page_permission = 'orders'
    policy_setting = POLICY

    def get(self, request):
        from rest_framework.response import Response
        active = enabled()
        return Response({'enabled':active,'stage':_stage(request.user,'orders') if active else None})


class FulfillmentTargetsView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'orders'

    def get(self, request):
        if not enabled():
            raise NotFound()
        if _stage(request.user,'orders') != 'MAKER':
            raise PermissionDenied('Order Maker authority required.')
        action = request.query_params.get('action', ACTION)
        if action not in ACTIONS:
            raise serializers.ValidationError({'action': 'Unknown order operation.'})
        statuses = (Order.OrderStatus.CONFIRMED, Order.OrderStatus.PROCESSING) if action == CANCEL else (Order.OrderStatus.CONFIRMED,)
        rows = Order.objects.filter(organization_id=request.user.organization_id,status__in=statuses,
            checkout_allocation__organization_id=request.user.organization_id,checkout_allocation__state=Allocation.State.COMMITTED)
        search = request.query_params.get('search','').strip()[:50]
        if search:
            rows = rows.filter(order_number__icontains=search)
        paginator = PageNumberPagination()
        paginator.page_size = 25
        page = paginator.paginate_queryset(rows.order_by('-order_date','-pk').values_list('pk',flat=True),request,view=self)
        results = []
        for pk in page:
            try:
                _, evidence = (_cancellation_snapshot if action == CANCEL else _snapshot)(request.user.organization_id,pk)
                results.append(evidence)
            except ApprovalConflict:
                continue
        return paginator.get_paginated_response(results)


class FulfillmentApprovalView(CategoryApprovalView):
    crm_page_permission = 'orders'
    policy_setting = POLICY
    actions = ACTIONS
    submit_serializer = SubmitFulfillment
    label = 'fulfillment'

    def initial(self, request, *args, **kwargs):
        if not enabled():
            raise NotFound()
        super().initial(request,*args,**kwargs)

    def prepare_payload(self, action, submitted, org_id):
        order, snapshot = (_cancellation_snapshot if action == CANCEL else _snapshot)(org_id,submitted['order_id'],lock=True)
        if (order.updated_at != parse_datetime(submitted['expected_updated_at'])
                or snapshot['fingerprint'] != submitted['expected_fingerprint']):
            raise ApprovalConflict('Order changed. Refresh and submit a fresh proposal.')
        return snapshot

    def check_duplicate(self, candidates, action, payload):
        if candidates.filter(payload__order_id=payload['order_id']).exists():
            raise ApprovalConflict('A live order proposal already exists for this order.')

    def validate_execution(self, row, org_id):
        order, snapshot = (_cancellation_snapshot if row.action == CANCEL else _snapshot)(org_id,row.payload['order_id'],lock=True)
        if snapshot != row.payload:
            raise ApprovalConflict('Order or payment evidence changed. Submit a fresh proposal.')
        return order

    def apply_operation(self, row, org, actor, validated):
        order = validated
        if row.action == CANCEL:
            return _cancel_locked(row, org, actor, order)
        order.status = Order.OrderStatus.PROCESSING
        order.save(update_fields=['status','updated_at'])
        OrderActivityEvent.objects.create(organization=org,order=order,event_type=OrderActivityEvent.EventType.STATUS,
            message='Fulfillment authorized: CONFIRMED → PROCESSING.',metadata={'approval_id':row.pk,'before':'CONFIRMED','after':'PROCESSING'},created_by=actor)
        create_audit_log(org,actor,'UPDATE','Order',order.pk,f'Fulfillment authorized through approval request #{row.pk}.')
        return order.pk


class FulfillmentDecisionView(ApprovalDecisionMixin,FulfillmentApprovalView):
    pass
