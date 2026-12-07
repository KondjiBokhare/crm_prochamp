"""Customer-owned returns and independent eligibility, warehouse and resolution approvals."""
import hashlib
import json
from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.db import transaction
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Organization
from accounts.permissions import HasCRMPagePermission
from .business_approvals import ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalView, StrictSerializer, _stage
from .models import (BusinessApprovalRequest as Approval, CheckoutAllocation as Allocation,
    Order, OrderShipment, OrderReturnRequest as Return, SecureReturnItem, SecureReturnReceipt, SecureReturnInspection, OrderActivityEvent, Notification, RazorpayAttempt, RazorpayRefund)
from .services import create_audit_log
from .shipment_approvals import DELIVER, delivery_enabled
from .storefront_account_views import IsStorefrontCustomer
from .storefront_utils import get_storefront_organization

POLICY = 'RETURN_APPROVAL_REQUIRED'
AUTHORIZE = 'AUTHORIZE_RETURN_PICKUP'
DECLINE = 'DECLINE_RETURN_REQUEST'
RECEIVE = 'CONFIRM_RETURN_RECEIPT'
INSPECT = 'CONFIRM_RETURN_INSPECTION'
from . import replacement_approvals as replacement
REPLACE = replacement.ACTION
from . import returned_refunds
REFUND = returned_refunds.ACTION
ACTIONS = (AUTHORIZE, DECLINE, RECEIVE, INSPECT, REPLACE, REFUND)
STATUS_FOR_ACTION = {AUTHORIZE: Return.Status.REQUESTED, DECLINE: Return.Status.REQUESTED, RECEIVE: Return.Status.APPROVED, INSPECT: Return.Status.ITEM_RECEIVED, REPLACE: Return.Status.INSPECTED, REFUND: Return.Status.INSPECTED}
WINDOW = timedelta(days=7)


def enabled():
    return bool(getattr(settings, POLICY, False) and delivery_enabled())


def _delivery(org_id, order_id, lock=False, refund_record=None):
    orders = Order.objects.filter(pk=order_id, organization_id=org_id, status=Order.OrderStatus.DELIVERED)
    allocations = Allocation.objects.filter(organization_id=org_id, order_id=order_id, state=Allocation.State.COMMITTED, expires_at__isnull=True)
    shipments = OrderShipment.objects.filter(order_id=order_id)
    if lock:
        allocations, orders, shipments = (q.select_for_update() for q in (allocations, orders, shipments))
    allocation, order = allocations.first(), orders.first()
    if not order or not allocation or not order.source_user_id or allocation.actor_id != order.source_user_id or not isinstance(order.crm_data, dict) or order.crm_data.get('source') != 'secure-checkout-v1':
        raise ApprovalConflict('A delivered secure checkout with committed allocation is required.')
    rows = list(shipments[:2])
    if len(rows) != 1:
        raise ApprovalConflict('Exactly one delivered shipment is required.')
    shipment = rows[0]
    if shipment.organization_id != org_id or shipment.status != OrderShipment.Status.DELIVERED or not shipment.delivered_at or shipment.delivered_at > timezone.now() or not shipment.shipped_at or shipment.shipped_at > shipment.delivered_at:
        raise ApprovalConflict('Delivered shipment evidence is inconsistent.')
    proof = Approval.objects.filter(organization_id=org_id, module='shipments', action=DELIVER,
        status=Approval.Status.APPLIED, result_id=shipment.pk, payload__order_id=order.pk,
        payload__shipment_id=shipment.pk, payload__shipment_after='DELIVERED').order_by('-pk').first()
    if not proof or not proof.payload.get('delivery_reference') or not proof.decided_at:
        raise ApprovalConflict('Approved delivery evidence is required.')
    if proof.payload.get('allocation_id') != allocation.pk or proof.payload.get('carrier') != shipment.carrier or proof.payload.get('tracking_number') != shipment.tracking_number:
        raise ApprovalConflict('Delivery approval no longer matches the shipment and allocation.')
    attempt = RazorpayAttempt.objects.filter(allocation=allocation).first()
    if order.crm_data.get('paymentMethod') == 'Cash on Delivery':
        if attempt or order.crm_data.get('paymentStatus') != 'COD collected — staff attested' or order.crm_data.get('codCollectionApprovalId') != proof.pk or not proof.payload.get('cod_collection_reference'):
            raise ApprovalConflict('COD collection evidence requires reconciliation.')
    elif (not attempt or attempt.state != RazorpayAttempt.State.PAID or not attempt.gateway_payment_id
            or not attempt.gateway_order_id or not attempt.key_id.startswith('rzp_test_')
            or attempt.amount != order.amount * Decimal(100) or order.crm_data.get('paymentStatus') != 'Paid — Razorpay Test Mode'
            or RazorpayRefund.objects.filter(attempt=attempt).exclude(pk=refund_record.pk if refund_record else None).exists()):
        raise ApprovalConflict('Prepaid capture evidence requires reconciliation.')
    if Return.objects.filter(order=order, secure_item__isnull=True).exists():
        raise ApprovalConflict('Legacy return requires staff reconciliation.')
    lines = list(allocation.lines.select_related('product').order_by('pk'))
    items = order.crm_data.get('items')
    if not lines or not isinstance(items, list) or any(not isinstance(i, dict) or type(i.get('id')) is not int or type(i.get('quantity')) is not int for i in items):
        raise ApprovalConflict('Order item evidence is inconsistent.')
    if sorted((i['id'], i['quantity']) for i in items) != sorted((l.product_id,l.quantity) for l in lines) or any(l.product.organization_id != org_id or l.quantity <= 0 for l in lines):
        raise ApprovalConflict('Order item evidence does not match allocation.')
    return order, allocation, shipment, proof, lines


def _public(item):
    row = item.return_request
    return {'id': row.pk, 'product_id': item.allocation_line.product_id, 'quantity': item.quantity,
        'preferred_resolution': item.preferred_resolution, 'reason': row.reason, 'description': row.description,
        'status': row.status, 'created_at': row.created_at.isoformat()}


class CustomerReturnPayload(StrictSerializer):
    product_id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    quantity = serializers.IntegerField(min_value=1, max_value=100)
    reason = serializers.ChoiceField(choices=Return.Reason.values)
    description = serializers.CharField(min_length=3, max_length=1000)
    preferred_resolution = serializers.ChoiceField(choices=('REFUND', 'REPLACEMENT'))


class CustomerReturnView(APIView):
    permission_classes = [IsStorefrontCustomer]

    def owned_order(self, request, order_number, lock=False):
        if not enabled():
            raise NotFound()
        org = get_storefront_organization()
        if org is None:
            raise NotFound()
        if lock:
            Organization.objects.select_for_update().get(pk=org.pk)
        if request.user.organization_id != org.pk:
            raise NotFound()
        order = Order.objects.filter(organization=org, customer__organization=org, source_user=request.user, order_number=order_number).first()
        if not order:
            raise NotFound()
        return org, order

    def get(self, request, order_number):
        org, order = self.owned_order(request, order_number)
        rows = SecureReturnItem.objects.filter(return_request__organization=org, return_request__order=order,
            return_request__requested_by=request.user).select_related('return_request','allocation_line')
        existing = [{**_public(i), **_warehouse_summary(i)} for i in rows]
        try:
            _, _, shipment, _, lines = _delivery(org.pk, order.pk)
            allowed = timezone.now() <= shipment.delivered_at + WINDOW
        except ApprovalConflict:
            return Response({'items': [], 'requests': existing, 'eligible': False})
        used = {i['product_id'] for i in existing}
        options = [{'product_id': l.product_id, 'name': next(str(v.get('name',''))[:180] for v in order.crm_data['items'] if v['id'] == l.product_id), 'quantity': l.quantity} for l in lines if l.product_id not in used] if allowed else []
        return Response({'items': options, 'requests': existing, 'eligible': bool(options)})

    @transaction.atomic
    def post(self, request, order_number):
        org, order = self.owned_order(request, order_number, lock=True)
        serializer = CustomerReturnPayload(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        order, _, shipment, _, lines = _delivery(org.pk, order.pk, lock=True)
        line = next((l for l in lines if l.product_id == data['product_id']), None)
        if not line or data['quantity'] > line.quantity:
            raise ApprovalConflict('Requested quantity is not part of this delivered purchase.')
        existing = SecureReturnItem.objects.filter(allocation_line=line).select_related('return_request').first()
        if existing:
            current = _public(existing)
            if existing.return_request.requested_by_id == request.user.pk and all(current[k] == v for k,v in data.items()):
                return Response(current, status=200)
            raise ApprovalConflict('A return already exists for this purchased product; contact support.')
        if timezone.now() > shipment.delivered_at + WINDOW:
            raise ApprovalConflict('The local seven-day return request window has ended.')
        if Return.objects.filter(organization=org, requested_by=request.user, created_at__gte=timezone.now()-timedelta(hours=1)).count() >= 10:
            raise ApprovalConflict('Return request limit reached. Try again later.')
        row = Return.objects.create(organization=org, order=order, requested_by=request.user,
            reason=data['reason'], description=data['description'], status=Return.Status.REQUESTED)
        item = SecureReturnItem.objects.create(return_request=row, allocation_line=line, quantity=data['quantity'], preferred_resolution=data['preferred_resolution'])
        OrderActivityEvent.objects.create(organization=org, order=order, event_type=OrderActivityEvent.EventType.RETURN,
            message=f'Customer submitted return #{row.pk}.', metadata={'return_request_id': row.pk}, created_by=request.user)
        create_audit_log(org, request.user, 'CREATE', 'OrderReturnRequest', row.pk, 'Customer return request received.')
        return Response(_public(item), status=201)


def _snapshot(org_id, return_id, lock=False, action=AUTHORIZE, after_inspection=False, refund_record=None):
    # Internal read-only evidence path for inventory disposition. Never a return action.
    if after_inspection and action != INSPECT:
        raise ApprovalConflict("Invalid inspection evidence request.")
    qs = Return.objects.filter(pk=return_id, organization_id=org_id, status=Return.Status.REFUND_PENDING if refund_record else Return.Status.INSPECTED if after_inspection else STATUS_FOR_ACTION[action])
    if lock:
        qs = qs.select_for_update()
    row = qs.first()
    if not row:
        raise ApprovalConflict('Return is not awaiting this operation.')
    item = SecureReturnItem.objects.filter(return_request=row).select_related('allocation_line').first()
    order, allocation, shipment, proof, lines = _delivery(org_id, row.order_id, lock=lock, refund_record=refund_record)
    if not item or row.requested_by_id != order.source_user_id or item.allocation_line.allocation_id != allocation.pk or not 1 <= item.quantity <= item.allocation_line.quantity or not shipment.delivered_at <= row.created_at <= shipment.delivered_at + WINDOW:
        raise ApprovalConflict('Return item or delivery eligibility requires reconciliation.')
    evidence = {**_public(item), 'return_id': row.pk, 'order_number': order.order_number, 'order_id': order.pk,
        'product_name': next(str(v.get('name',''))[:180] for v in order.crm_data['items'] if v['id'] == item.allocation_line.product_id), 'purchased_quantity': item.allocation_line.quantity,
        'delivery_approval_id': proof.pk, 'delivered_at': shipment.delivered_at.isoformat(),
        'shipment_id': shipment.pk, 'shipment_updated_at': shipment.updated_at.isoformat(),
        'expected_updated_at': row.updated_at.isoformat(), 'order_updated_at': order.updated_at.isoformat()}
    if action in (RECEIVE, INSPECT):
        pickup = Approval.objects.filter(organization_id=org_id, module='returns', action=AUTHORIZE,
            status=Approval.Status.APPLIED, result_id=row.pk, payload__return_id=row.pk).first()
        if not _matching_approval(pickup, evidence) or pickup.payload.get('status') != Return.Status.REQUESTED:
            raise ApprovalConflict('Matching applied pickup authorization required.')
        evidence['pickup_approval_id'] = pickup.pk
        receipt = SecureReturnReceipt.objects.filter(item=item).select_related('approval').first()
        if action == RECEIVE:
            if receipt:
                raise ApprovalConflict('A warehouse receipt already exists.')
        else:
            if not receipt or receipt.organization_id != org_id or receipt.quantity != item.quantity or (not after_inspection and SecureReturnInspection.objects.filter(receipt=receipt).exists()):
                raise ApprovalConflict('A matching, uninspected receipt is required.')
            receipt_data = {'receipt_reference': receipt.reference, 'received_quantity': receipt.quantity,
                'serial_mode': receipt.serial_mode, 'serial_numbers': receipt.serial_numbers, 'physically_received': True}
            receipt_approval = receipt.approval
            if (receipt_approval.action != RECEIVE or receipt_approval.organization_id != org_id or
                receipt_approval.module != 'returns' or receipt_approval.payload.get('status') != Return.Status.APPROVED or not _matching_approval(receipt_approval, evidence) or
                any(receipt_approval.payload.get(k) != v for k,v in receipt_data.items())):
                raise ApprovalConflict('Applied warehouse receipt evidence does not match.')
            evidence.update(receipt_data, receipt_id=receipt.pk, receipt_approval_id=receipt_approval.pk)
    evidence['fingerprint'] = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()
    return row, evidence


def _matching_approval(proof, current):
    # Return lifecycle updates change only these snapshot fields. All other prior
    # evidence must still match, including delivery, item and order versions.
    if not proof or proof.status != Approval.Status.APPLIED or proof.result_id != current['return_id'] or not proof.decided_at or not proof.reviewer_id or not proof.approver_id:
        return False
    if len({proof.maker_id, proof.reviewer_id, proof.approver_id}) != 3:
        return False
    for key, value in current.items():
        if key not in ('status','expected_updated_at','fingerprint') and proof.payload.get(key) != value:
            return False
    return True


def _warehouse_payload(action, submitted, target, org_id):
    if action == RECEIVE:
        data = {k: submitted[k] for k in ('receipt_reference','received_quantity','serial_mode','serial_numbers','physically_received')}
        if data['received_quantity'] != target['quantity']:
            raise ApprovalConflict('Received quantity must equal authorized quantity; quarantine discrepancies.')
        if SecureReturnReceipt.objects.filter(organization_id=org_id, reference=data['receipt_reference']).exists():
            raise ApprovalConflict('Warehouse receipt reference already used.')
        return data
    if action == INSPECT:
        data = {k: submitted[k] for k in ('inspection_reference','identity_reference','saleable_quantity','damaged_quantity','hold_quantity','findings','identity_checked')}
        if sum(data[k] for k in ('saleable_quantity','damaged_quantity','hold_quantity')) != target['received_quantity']:
            raise ApprovalConflict('Condition counts must equal received quantity.')
        return data
    return {}


class ReturnCapabilitiesView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'returns'
    def get(self, request):
        active = enabled()
        return Response({'enabled': active, 'stage': _stage(request.user, 'returns') if active else None, **({'replacement_enabled':True} if replacement.enabled() else {}), **({'return_refund_enabled':True} if returned_refunds.enabled(request.user.organization_id) else {})})


class ReturnRecordsView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'returns'
    def get(self, request):
        if not enabled():
            raise NotFound()
        qs = SecureReturnItem.objects.filter(return_request__organization_id=request.user.organization_id).select_related('return_request__order','allocation_line__product').order_by('-return_request_id')
        action = request.query_params.get('action', AUTHORIZE)
        if action not in ACTIONS:
            raise serializers.ValidationError({'action': 'Unknown return operation.'})
        if request.query_params.get('targets') == '1':
            if _stage(request.user, 'returns') != 'MAKER':
                raise PermissionDenied('Return Maker authority required.')
            qs = qs.filter(return_request__status=STATUS_FOR_ACTION[action])
        search = request.query_params.get('search','').strip()[:50]
        if search:
            qs = qs.filter(return_request__order__order_number__icontains=search)
        paginator = PageNumberPagination(); paginator.page_size = 25
        page = paginator.paginate_queryset(qs, request, view=self)
        results = []
        for item in page:
            if request.query_params.get('targets') == '1':
                try:
                    _, evidence = (replacement.snapshot(request.user.organization_id, item.return_request_id) if action == REPLACE else returned_refunds.snapshot(request.user.organization_id, item.return_request_id) if action == REFUND else _snapshot(request.user.organization_id, item.return_request_id, action=action))
                    results.append(evidence)
                except ApprovalConflict:
                    continue
            else:
                results.append({**_public(item), **_warehouse_summary(item, staff=True), 'order_number': item.return_request.order.order_number, 'product_name': item.allocation_line.product.name})
        return paginator.get_paginated_response(results)


def _warehouse_summary(item, staff=False):
    receipt = SecureReturnReceipt.objects.filter(item=item).first()
    if not receipt:
        return {}
    data = {'received_quantity': receipt.quantity}
    if staff:
        data.update(receipt_reference=receipt.reference, receipt_approval_id=receipt.approval_id)
    inspection = SecureReturnInspection.objects.filter(receipt=receipt).first()
    if inspection:
        data.update(saleable_quantity=inspection.saleable_quantity, damaged_quantity=inspection.damaged_quantity, hold_quantity=inspection.hold_quantity)
        if staff:
            data.update(inspection_reference=inspection.reference, inspection_approval_id=inspection.approval_id)
            from .models import SecureReturnDisposition
            disposition = SecureReturnDisposition.objects.filter(inspection=inspection, organization_id=receipt.organization_id).first()
            if disposition:
                data.update(disposition_completed=True, disposition_reference=disposition.reference, disposition_approval_id=disposition.approval_id)
    from .models import SecureReplacement
    rep = SecureReplacement.objects.filter(item=item, order__organization_id=item.return_request.organization_id, order__source_user_id=item.return_request.requested_by_id).select_related('order').first()
    if rep:
        data.update(replacement_order_number=rep.order.order_number, replacement_order_status=rep.order.status)
    refund = RazorpayRefund.objects.filter(return_item=item,attempt__allocation__organization_id=item.return_request.organization_id).first()
    if refund:
        data.update(return_refund_state=refund.state,return_refund_amount_paise=refund.amount)
        if staff:
            data.update(return_refund_record_id=refund.pk, return_refund_diagnostic=refund.last_diagnostic,
                        return_refund_next_attempt_at=refund.next_attempt_at.isoformat())
    return data


class ReturnPayload(StrictSerializer):
    return_id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    expected_fingerprint = serializers.RegexField(r'\A[0-9a-f]{64}\Z')


class ReceiptPayload(ReturnPayload):
    receipt_reference = serializers.RegexField(r'\A[A-Za-z0-9][A-Za-z0-9._:/-]{2,119}\Z')
    received_quantity = serializers.IntegerField(min_value=1, max_value=100)
    physically_received = serializers.BooleanField()
    serial_mode = serializers.ChoiceField(choices=('SERIALIZED','NON_SERIALIZED'))
    serial_numbers = serializers.ListField(child=serializers.RegexField(r'\A[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}\Z'), max_length=100, allow_empty=True)
    def validate(self, attrs):
        if self.initial_data.get('physically_received') is not True:
            raise serializers.ValidationError('Explicit receipt and segregation attestation required.')
        attrs['receipt_reference'] = attrs['receipt_reference'].upper()
        if any(not isinstance(v, str) for v in self.initial_data['serial_numbers']):
            raise serializers.ValidationError('Serial numbers must be strings.')
        serials = attrs['serial_numbers']
        if len({v.casefold() for v in serials}) != len(serials) or (len(serials) != attrs['received_quantity'] if attrs['serial_mode'] == 'SERIALIZED' else bool(serials)):
            raise serializers.ValidationError('Record one distinct serial per unit, or explicitly select non-serialized.')
        attrs['serial_numbers'] = serials
        return attrs


class InspectionPayload(ReturnPayload):
    inspection_reference = serializers.CharField(min_length=3, max_length=120)
    identity_reference = serializers.CharField(min_length=3, max_length=120)
    saleable_quantity = serializers.IntegerField(min_value=0, max_value=100)
    damaged_quantity = serializers.IntegerField(min_value=0, max_value=100)
    hold_quantity = serializers.IntegerField(min_value=0, max_value=100)
    findings = serializers.CharField(min_length=3, max_length=1000)
    identity_checked = serializers.BooleanField()
    def validate(self, attrs):
        if self.initial_data.get('identity_checked') is not True:
            raise serializers.ValidationError('Explicit product identity and physical condition attestation required.')
        return attrs


class ReplacementPayload(ReturnPayload):
    address_confirmed = serializers.BooleanField()
    def validate(self, attrs):
        if self.initial_data.get('address_confirmed') is not True:
            raise serializers.ValidationError('Confirm customer agreement to reuse the original delivery address.')
        return attrs


class SubmitReturn(StrictSerializer):
    action = serializers.ChoiceField(choices=ACTIONS)
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)
    def validate(self, attrs):
        serializer = {RECEIVE: ReceiptPayload, INSPECT: InspectionPayload, REPLACE: ReplacementPayload}.get(attrs['action'], ReturnPayload)
        s = serializer(data=attrs['payload']); s.is_valid(raise_exception=True)
        attrs['payload'] = dict(s.validated_data)
        return attrs


class ReturnApprovalView(CategoryApprovalView):
    crm_page_permission = 'returns'
    policy_setting = POLICY
    actions = ACTIONS
    submit_serializer = SubmitReturn
    label = 'return'
    def initial(self, request, *args, **kwargs):
        if not enabled():
            raise NotFound()
        super().initial(request, *args, **kwargs)
    def prepare_payload(self, action, submitted, org_id):
        _, evidence = (replacement.snapshot(org_id, submitted['return_id'], lock=True) if action == REPLACE else returned_refunds.snapshot(org_id, submitted['return_id'], lock=True) if action == REFUND else _snapshot(org_id, submitted['return_id'], lock=True, action=action))
        if evidence['fingerprint'] != submitted['expected_fingerprint']:
            raise ApprovalConflict('Return evidence changed. Refresh.')
        if action == REPLACE:
            evidence['address_confirmed'] = True
        else:
            evidence.update(_warehouse_payload(action, submitted, evidence, org_id))
        return evidence
    def check_duplicate(self, candidates, action, payload):
        if candidates.filter(payload__return_id=payload['return_id']).exists():
            raise ApprovalConflict('A live return proposal already exists.')
    def validate_execution(self, row, org_id):
        if row.action == REPLACE:
            target, evidence = replacement.snapshot(org_id, row.payload['return_id'], lock=True)
            if row.payload.get('address_confirmed') is not True:
                raise ApprovalConflict('Address attestation missing.')
            evidence['address_confirmed'] = True
        elif row.action == REFUND:
            target, evidence = returned_refunds.snapshot(org_id, row.payload['return_id'], lock=True)
        else:
            target, evidence = _snapshot(org_id, row.payload['return_id'], lock=True, action=row.action)
        if row.action in (RECEIVE, INSPECT):
            fields = ReceiptPayload if row.action == RECEIVE else InspectionPayload
            input_data = {k: row.payload[k] for k in fields().fields if k in row.payload}
            input_data['expected_fingerprint'] = row.payload['fingerprint']
            validator = fields(data=input_data)
            if not validator.is_valid():
                raise ApprovalConflict('Stored warehouse evidence is invalid.')
            evidence.update(_warehouse_payload(row.action, validator.validated_data, evidence, org_id))
        if row.payload != evidence:
            raise ApprovalConflict('Return evidence changed. Submit a fresh proposal.')
        return target
    def apply_operation(self, row, org, actor, validated):
        if row.action == REPLACE:
            return replacement.create_replacement(row, org, actor, validated)
        if row.action == REFUND:
            return returned_refunds.queue(row, org, actor, validated)
        target = validated
        if row.action == RECEIVE:
            p = row.payload
            SecureReturnReceipt.objects.create(item=target.secure_item, approval=row, organization=org,
                reference=p['receipt_reference'], quantity=p['received_quantity'], serial_mode=p['serial_mode'], serial_numbers=p['serial_numbers'])
            target.status = Return.Status.ITEM_RECEIVED
            message = 'Warehouse receipt authorized; goods held for inspection.'
        elif row.action == INSPECT:
            p = row.payload
            SecureReturnInspection.objects.create(receipt_id=p['receipt_id'], approval=row, reference=p['inspection_reference'],
                identity_reference=p['identity_reference'], saleable_quantity=p['saleable_quantity'], damaged_quantity=p['damaged_quantity'],
                hold_quantity=p['hold_quantity'], findings=p['findings'])
            target.status = Return.Status.INSPECTED
            message = 'Warehouse inspection authorized; awaiting resolution. No refund or stock release yet.'
        else:
            target.status = Return.Status.APPROVED if row.action == AUTHORIZE else Return.Status.REJECTED
            message = 'Return pickup authorized; awaiting physical receipt.' if row.action == AUTHORIZE else 'Return eligibility declined; contact support for details.'
        target.reviewed_by = actor
        target.resolution_note = f'{row.action} recorded in approval #{row.pk}.'
        target.save(update_fields=['status','reviewed_by','resolution_note','updated_at'])
        OrderActivityEvent.objects.create(organization=org, order=target.order, event_type=OrderActivityEvent.EventType.RETURN,
            message=message, metadata={'return_request_id': target.pk, 'approval_id': row.pk}, created_by=actor)
        create_audit_log(org, actor, 'UPDATE', 'OrderReturnRequest', target.pk, f'{message} Approval #{row.pk}.')
        email = target.requested_by.email
        if email:
            Notification.objects.create(organization=org, title='Return request update', message=f'Order {target.order.order_number}: {message}',
                audience='customer', recipient_email=email, notification_type='order', source='return-approval', link='/orders',
                metadata={'return_request_id': target.pk}, created_by=actor)
        return target.pk


class ReturnDecisionView(ApprovalDecisionMixin, ReturnApprovalView):
    pass
