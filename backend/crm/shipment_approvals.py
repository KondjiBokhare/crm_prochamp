"""Manual whole-order packing and courier handover, authorized independently.

No courier booking or independent carrier/bank verification; delivery evidence is staff-attested.
All writes use the shared organization lock and immutable approval receipts.
"""
import hashlib
import json
from decimal import Decimal
from django.conf import settings
from django.db import connection
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.permissions import HasCRMPagePermission
from .business_approvals import ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalView, StrictSerializer, _stage
from .models import BusinessApprovalRequest as Approval, CheckoutAllocation as Allocation, Order, OrderShipment, OrderActivityEvent
from .order_fulfillment_approvals import _snapshot as order_snapshot, ACTION as FULFILLMENT_ACTION, CANCELLATION_ACTIONS, PACKED_ACTIONS
from .services import create_audit_log

POLICY = 'SHIPMENT_APPROVAL_REQUIRED'
PACK = 'CONFIRM_PACKING'
DISPATCH = 'CONFIRM_DISPATCH'
OUT_FOR_DELIVERY = 'CONFIRM_OUT_FOR_DELIVERY'
DELIVER = 'CONFIRM_DELIVERY'
EXCEPTION = 'REPORT_DELIVERY_EXCEPTION'
DELIVERY_ACTIONS = (OUT_FOR_DELIVERY, DELIVER, EXCEPTION)
DELIVERY_TRANSITIONS = {
    'IN_TRANSIT': (OUT_FOR_DELIVERY, EXCEPTION),
    'OUT_FOR_DELIVERY': (DELIVER, EXCEPTION),
    'EXCEPTION': (OUT_FOR_DELIVERY,),
}
DELIVERY_STATUS = {OUT_FOR_DELIVERY: 'OUT_FOR_DELIVERY', DELIVER: 'DELIVERED', EXCEPTION: 'EXCEPTION'}


def delivery_enabled():
    return bool(getattr(settings, 'DELIVERY_APPROVAL_REQUIRED', False) and enabled())


def enabled():
    return bool(getattr(settings, POLICY, False) and settings.SECURE_CHECKOUT_ENABLED
                and settings.ORDER_FULFILLMENT_APPROVAL_REQUIRED and connection.vendor == 'postgresql')


class ShipmentPayload(StrictSerializer):
    order_id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    expected_updated_at = serializers.DateTimeField()
    expected_fingerprint = serializers.RegexField(r'\A[0-9a-f]{64}\Z')
    carrier = serializers.CharField(max_length=100, required=False)
    tracking_number = serializers.RegexField(r'\A[A-Za-z0-9][A-Za-z0-9._/-]{0,119}\Z', required=False)
    packing_reference = serializers.CharField(max_length=120, required=False)
    handover_reference = serializers.CharField(max_length=120, required=False)

    delivery_reference = serializers.CharField(max_length=120, required=False)
    cod_collection_reference = serializers.CharField(max_length=120, required=False)
    cod_collected_amount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal("0.00"), required=False)

    def validate(self, attrs):
        if 'cod_collected_amount' in attrs:
            attrs['cod_collected_amount'] = str(attrs['cod_collected_amount'])
        attrs['expected_updated_at'] = attrs['expected_updated_at'].isoformat()
        return attrs


class SubmitShipment(StrictSerializer):
    action = serializers.ChoiceField(choices=(PACK, DISPATCH, *DELIVERY_ACTIONS))
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)

    def validate(self, attrs):
        serializer = ShipmentPayload(data=attrs['payload'])
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        required = {'order_id', 'expected_updated_at', 'expected_fingerprint'}
        action = attrs['action']
        if action == PACK:
            required |= {'carrier', 'tracking_number', 'packing_reference'}
        elif action == DISPATCH:
            required |= {'handover_reference'}
        else:
            required |= {'delivery_reference'}
            if action == DELIVER and ('cod_collected_amount' in data or 'cod_collection_reference' in data):
                required |= {'cod_collected_amount', 'cod_collection_reference'}
        if set(data) != required:
            raise serializers.ValidationError({'payload': 'Provide only the required fields for this shipment operation.'})
        attrs['payload'] = data
        return attrs


def _delivery_snapshot(org_id, order_id, *, lock=False, action=None):
    if not delivery_enabled():
        raise ApprovalConflict('Delivery approval is disabled.')
    order, evidence = order_snapshot(org_id, order_id, lock=lock,
        expected_status=Order.OrderStatus.SHIPPED, allow_shipment=True)
    qs = order.shipments.all().order_by('pk')
    if lock:
        qs = qs.select_for_update()
    shipments = list(qs[:2])
    if len(shipments) != 1:
        raise ApprovalConflict('Exactly one approved shipment is required.')
    shipment = shipments[0]
    allowed = DELIVERY_TRANSITIONS.get(shipment.status, ())
    if shipment.organization_id != org_id or not shipment.shipped_at or shipment.delivered_at or not allowed:
        raise ApprovalConflict('Shipment is not eligible for a delivery update.')
    action = action or allowed[0]
    if action not in allowed:
        raise ApprovalConflict('Delivery transition is not allowed.')
    fulfillment = Approval.objects.filter(organization_id=org_id, module='orders', action=FULFILLMENT_ACTION,
        status=Approval.Status.APPLIED, result_id=order.pk, payload__order_id=order.pk,
        payload__fingerprint=evidence['fingerprint']).first()
    if not fulfillment:
        raise ApprovalConflict('Matching fulfillment evidence is required.')
    history = Approval.objects.filter(organization_id=org_id, module='shipments', status=Approval.Status.APPLIED,
        result_id=shipment.pk, payload__order_id=order.pk)
    packing = history.filter(action=PACK, payload__fulfillment_id=fulfillment.pk,
        payload__carrier=shipment.carrier, payload__tracking_number=shipment.tracking_number).first()
    if not packing:
        raise ApprovalConflict('Matching packing evidence is required.')
    dispatch = history.filter(action=DISPATCH, payload__fulfillment_id=fulfillment.pk,
        payload__packing_approval_id=packing.pk, payload__shipment_id=shipment.pk,
        payload__carrier=shipment.carrier, payload__tracking_number=shipment.tracking_number).first()
    if not dispatch or not dispatch.payload.get('handover_reference'):
        raise ApprovalConflict('Matching dispatch evidence is required.')
    last = history.filter(action__in=DELIVERY_ACTIONS).order_by('-decided_at', '-pk').first()
    if (last and (last.payload.get('shipment_after') != shipment.status or last.payload.get('dispatch_approval_id') != dispatch.pk)) or (not last and shipment.status != 'IN_TRANSIT'):
        raise ApprovalConflict('Current shipment status does not match approved history.')
    evidence.update(fulfillment_id=fulfillment.pk, packing_approval_id=packing.pk, dispatch_approval_id=dispatch.pk,
        previous_delivery_approval_id=last.pk if last else None, shipment_id=shipment.pk,
        carrier=shipment.carrier, tracking_number=shipment.tracking_number,
        packing_reference=packing.payload['packing_reference'], handover_reference=dispatch.payload['handover_reference'],
        shipment_updated_at=shipment.updated_at.isoformat(), shipped_at=shipment.shipped_at.isoformat(),
        shipment_before=shipment.status, before='SHIPPED', allowed_actions=list(allowed),
        cod_collection_required=order.crm_data.get('paymentMethod') == 'Cash on Delivery')
    evidence['fingerprint'] = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()
    evidence.update(action=action, shipment_after=DELIVERY_STATUS[action], after='DELIVERED' if action == DELIVER else 'SHIPPED')
    return order, shipment, evidence


def _delivery_fields(action, submitted, evidence):
    evidence['delivery_reference'] = submitted['delivery_reference']
    fields = ('cod_collection_reference', 'cod_collected_amount')
    if action == DELIVER and evidence['cod_collection_required']:
        if not all(k in submitted for k in fields) or Decimal(submitted['cod_collected_amount']) != Decimal(evidence['amount']):
            raise ApprovalConflict('COD collection evidence and exact order amount are required.')
        evidence.update({k: submitted[k] for k in fields})
    elif any(k in submitted for k in fields):
        raise ApprovalConflict('COD collection fields are not allowed for this operation.')


def _snapshot(org_id, order_id, *, lock=False, action=None, for_cancellation=False, allow_refund=False):
    if action in DELIVERY_ACTIONS or (action is None and Order.objects.filter(organization_id=org_id, pk=order_id, status=Order.OrderStatus.SHIPPED).exists()):
        return _delivery_snapshot(org_id, order_id, lock=lock, action=action)
    order, evidence = order_snapshot(org_id, order_id, lock=lock,
        expected_status=Order.OrderStatus.PROCESSING, allow_shipment=True, allow_refund=allow_refund)
    if not for_cancellation and Approval.objects.filter(organization_id=org_id, module='orders', action__in=CANCELLATION_ACTIONS,
            payload__order_id=order_id, status__in=[Approval.Status.PENDING_REVIEW, Approval.Status.PENDING_APPROVAL],
            expires_at__gt=timezone.now()).exists():
        raise ApprovalConflict('An active cancellation request blocks packing until resolved.')
    # A status string alone must never authorize packing. Verify the historical
    # applied fulfillment receipt against current immutable order evidence.
    fulfillment = Approval.objects.filter(organization_id=org_id, module='orders', action=FULFILLMENT_ACTION,
        status=Approval.Status.APPLIED, result_id=order.pk, payload__order_id=order.pk,
        payload__fingerprint=evidence['fingerprint']).first()
    if not fulfillment:
        raise ApprovalConflict('A matching applied fulfillment approval is required.')
    qs = order.shipments.all().order_by('pk')
    if lock:
        qs = qs.select_for_update()
    shipments = list(qs[:2])
    if len(shipments) > 1:
        raise ApprovalConflict('Multiple shipments require manual reconciliation.')
    shipment = shipments[0] if shipments else None
    evidence.update(fulfillment_id=fulfillment.pk, before='PROCESSING', after='PROCESSING', action=PACK,
                    shipment_id=None, packing_approval_id=None)
    if shipment:
        if shipment.organization_id != org_id or shipment.status != OrderShipment.Status.PREPARING or shipment.shipped_at or shipment.delivered_at:
            raise ApprovalConflict('Shipment is unavailable for dispatch.')
        packing = Approval.objects.filter(organization_id=org_id, module='shipments', action=PACK,
            status=Approval.Status.APPLIED, result_id=shipment.pk, payload__order_id=order.pk).first()
        if not packing or packing.payload.get('carrier') != shipment.carrier or packing.payload.get('tracking_number') != shipment.tracking_number or packing.payload.get('fulfillment_id') != fulfillment.pk:
            raise ApprovalConflict('Matching approved packing evidence is required.')
        evidence.update(action=DISPATCH, after='SHIPPED', shipment_id=shipment.pk,
            packing_approval_id=packing.pk, carrier=shipment.carrier, tracking_number=shipment.tracking_number,
            packing_reference=packing.payload['packing_reference'], shipment_updated_at=shipment.updated_at.isoformat())
        if not for_cancellation:
            # A rejected/expired unpacking request makes old handover evidence stale.
            prior = Approval.objects.filter(organization_id=org_id, module='orders', action__in=PACKED_ACTIONS,
                payload__order_id=order.pk).order_by('-pk').first()
            if prior:
                evidence.update(last_packed_cancellation_id=prior.pk, last_packed_cancellation_status=prior.status)
    evidence['fingerprint'] = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()
    return order, shipment, evidence


def _check_tracking(org_id, tracking):
    if OrderShipment.objects.filter(organization_id=org_id, tracking_number__iexact=tracking).exists():
        raise ApprovalConflict('Tracking number is already recorded for this organization.')


class ShipmentCapabilitiesView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'shipments'

    def get(self, request):
        active = enabled()
        return Response({'enabled': active, 'stage': _stage(request.user, 'shipments') if active else None})


class ShipmentTargetsView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'shipments'

    def get(self, request):
        if not enabled():
            raise NotFound()
        if _stage(request.user, 'shipments') != 'MAKER':
            raise PermissionDenied('Shipment Maker authority required.')
        from django.db.models import Q
        eligible = Q(status=Order.OrderStatus.PROCESSING)
        if delivery_enabled():
            eligible |= Q(status=Order.OrderStatus.SHIPPED, shipments__status__in=DELIVERY_TRANSITIONS)
        rows = Order.objects.filter(eligible, organization_id=request.user.organization_id,
            checkout_allocation__organization_id=request.user.organization_id, checkout_allocation__state=Allocation.State.COMMITTED)
        search = request.query_params.get('search', '').strip()[:50]
        if search:
            rows = rows.filter(order_number__icontains=search)
        paginator = PageNumberPagination(); paginator.page_size = 25
        page = paginator.paginate_queryset(rows.order_by('-order_date', '-pk').values_list('pk', flat=True).distinct(), request, view=self)
        results = []
        for pk in page:
            try:
                _, _, evidence = _snapshot(request.user.organization_id, pk)
                results.append(evidence)
            except ApprovalConflict:
                continue
        return paginator.get_paginated_response(results)


class ShipmentApprovalView(CategoryApprovalView):
    crm_page_permission = 'shipments'
    policy_setting = POLICY
    actions = (PACK, DISPATCH, *DELIVERY_ACTIONS)
    submit_serializer = SubmitShipment
    label = 'shipment'

    def initial(self, request, *args, **kwargs):
        if not enabled():
            raise NotFound()
        super().initial(request, *args, **kwargs)

    def prepare_payload(self, action, submitted, org_id):
        order, _, evidence = _snapshot(org_id, submitted['order_id'], lock=True, action=action)
        if action != evidence['action'] or order.updated_at != parse_datetime(submitted['expected_updated_at']) or submitted['expected_fingerprint'] != evidence['fingerprint']:
            raise ApprovalConflict('Shipment evidence changed. Refresh the target.')
        if action == PACK:
            _check_tracking(org_id, submitted['tracking_number'])
            evidence.update({k: submitted[k] for k in ('carrier', 'tracking_number', 'packing_reference')})
        elif action == DISPATCH:
            evidence['handover_reference'] = submitted['handover_reference']
        else:
            _delivery_fields(action, submitted, evidence)
        return evidence

    def check_duplicate(self, candidates, action, payload):
        if candidates.filter(payload__order_id=payload['order_id']).exists():
            raise ApprovalConflict('A live shipment proposal already exists for this order.')
        if action == PACK and candidates.filter(action=PACK, payload__tracking_number__iexact=payload['tracking_number']).exists():
            raise ApprovalConflict('A live packing proposal already uses this tracking number.')

    def validate_execution(self, row, org_id):
        order, shipment, evidence = _snapshot(org_id, row.payload['order_id'], lock=True, action=row.action)
        if row.action == PACK:
            _check_tracking(org_id, row.payload['tracking_number'])
            evidence.update({k: row.payload[k] for k in ('carrier', 'tracking_number', 'packing_reference')})
        elif row.action == DISPATCH:
            evidence['handover_reference'] = row.payload['handover_reference']
        else:
            _delivery_fields(row.action, row.payload, evidence)
        if row.payload != evidence or row.action != evidence['action']:
            raise ApprovalConflict('Order or shipment evidence changed. Submit a fresh proposal.')
        return order, shipment

    def apply_operation(self, row, org, actor, validated):
        order, shipment = validated
        if row.action == PACK:
            shipment = OrderShipment.objects.create(organization=org, order=order, carrier=row.payload['carrier'],
                tracking_number=row.payload['tracking_number'], status=OrderShipment.Status.PREPARING, created_by=actor)
            message = 'Packing and tracking record authorized; awaiting courier handover.'
        elif row.action == DISPATCH:
            shipment.status = OrderShipment.Status.IN_TRANSIT
            shipment.shipped_at = timezone.now()
            shipment.save(update_fields=['status', 'shipped_at', 'updated_at'])
            order.status = Order.OrderStatus.SHIPPED
            order.save(update_fields=['status', 'updated_at'])
            message = 'Manual courier handover authorized; order marked shipped.'
            from .views import _create_customer_order_notification
            _create_customer_order_notification(order, Order.OrderStatus.SHIPPED, created_by=actor, shipment=shipment)
        else:
            shipment.status = DELIVERY_STATUS[row.action]
            fields = ['status', 'updated_at']
            if row.action == DELIVER:
                shipment.delivered_at = timezone.now()
                fields.append('delivered_at')
                order.status = Order.OrderStatus.DELIVERED
                order_fields = ['status', 'updated_at']
                if row.payload['cod_collection_required']:
                    order.crm_data = {**order.crm_data, 'paymentStatus': 'COD collected — staff attested',
                        'codCollectionApprovalId': row.pk}
                    order_fields.append('crm_data')
                order.save(update_fields=order_fields)
            shipment.save(update_fields=fields)
            message = f'Manual shipment evidence authorized: {row.payload["shipment_before"]} → {shipment.status}.'
            if row.action == DELIVER:
                from .views import _create_customer_order_notification
                from .replacement_approvals import SOURCE as REPLACEMENT_SOURCE, complete_delivery
                if order.crm_data.get('source') == REPLACEMENT_SOURCE:
                    complete_delivery(order, org, actor)
                _create_customer_order_notification(order, Order.OrderStatus.DELIVERED, created_by=actor, shipment=shipment)
        OrderActivityEvent.objects.create(organization=org, order=order, event_type=OrderActivityEvent.EventType.SHIPMENT,
            message=message, metadata={'approval_id': row.pk, 'shipment_id': shipment.pk, 'status': shipment.status}, created_by=actor)
        create_audit_log(org, actor, 'CREATE' if row.action == PACK else 'UPDATE', 'OrderShipment', shipment.pk,
            f'{message} Approval #{row.pk}.')
        return shipment.pk


class ShipmentDecisionView(ApprovalDecisionMixin, ShipmentApprovalView):
    pass
