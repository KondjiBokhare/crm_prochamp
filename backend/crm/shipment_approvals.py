"""Manual whole-order packing and courier handover, authorized independently.

No courier booking, external label creation, payment collection or delivery claim.
All writes use the shared organization lock and immutable approval receipts.
"""
import hashlib
import json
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
from .order_fulfillment_approvals import _snapshot as order_snapshot, ACTION as FULFILLMENT_ACTION
from .services import create_audit_log

POLICY = 'SHIPMENT_APPROVAL_REQUIRED'
PACK = 'CONFIRM_PACKING'
DISPATCH = 'CONFIRM_DISPATCH'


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

    def validate(self, attrs):
        attrs['expected_updated_at'] = attrs['expected_updated_at'].isoformat()
        return attrs


class SubmitShipment(StrictSerializer):
    action = serializers.ChoiceField(choices=(PACK, DISPATCH))
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)

    def validate(self, attrs):
        serializer = ShipmentPayload(data=attrs['payload'])
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        required = {'order_id', 'expected_updated_at', 'expected_fingerprint'}
        required |= {'carrier', 'tracking_number', 'packing_reference'} if attrs['action'] == PACK else {'handover_reference'}
        if set(data) != required:
            raise serializers.ValidationError({'payload': 'Provide only the required fields for this shipment operation.'})
        attrs['payload'] = data
        return attrs


def _snapshot(org_id, order_id, *, lock=False):
    order, evidence = order_snapshot(org_id, order_id, lock=lock,
        expected_status=Order.OrderStatus.PROCESSING, allow_shipment=True)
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
        rows = Order.objects.filter(organization_id=request.user.organization_id, status=Order.OrderStatus.PROCESSING,
            checkout_allocation__organization_id=request.user.organization_id, checkout_allocation__state=Allocation.State.COMMITTED)
        search = request.query_params.get('search', '').strip()[:50]
        if search:
            rows = rows.filter(order_number__icontains=search)
        paginator = PageNumberPagination(); paginator.page_size = 25
        page = paginator.paginate_queryset(rows.order_by('-order_date', '-pk').values_list('pk', flat=True), request, view=self)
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
    actions = (PACK, DISPATCH)
    submit_serializer = SubmitShipment
    label = 'shipment'

    def initial(self, request, *args, **kwargs):
        if not enabled():
            raise NotFound()
        super().initial(request, *args, **kwargs)

    def prepare_payload(self, action, submitted, org_id):
        order, _, evidence = _snapshot(org_id, submitted['order_id'], lock=True)
        if action != evidence['action'] or order.updated_at != parse_datetime(submitted['expected_updated_at']) or submitted['expected_fingerprint'] != evidence['fingerprint']:
            raise ApprovalConflict('Shipment evidence changed. Refresh the target.')
        if action == PACK:
            _check_tracking(org_id, submitted['tracking_number'])
            evidence.update({k: submitted[k] for k in ('carrier', 'tracking_number', 'packing_reference')})
        else:
            evidence['handover_reference'] = submitted['handover_reference']
        return evidence

    def check_duplicate(self, candidates, action, payload):
        if candidates.filter(payload__order_id=payload['order_id']).exists():
            raise ApprovalConflict('A live shipment proposal already exists for this order.')
        if action == PACK and candidates.filter(action=PACK, payload__tracking_number__iexact=payload['tracking_number']).exists():
            raise ApprovalConflict('A live packing proposal already uses this tracking number.')

    def validate_execution(self, row, org_id):
        order, shipment, evidence = _snapshot(org_id, row.payload['order_id'], lock=True)
        if row.action == PACK:
            _check_tracking(org_id, row.payload['tracking_number'])
            evidence.update({k: row.payload[k] for k in ('carrier', 'tracking_number', 'packing_reference')})
        else:
            evidence['handover_reference'] = row.payload['handover_reference']
        if row.payload != evidence or row.action != evidence['action']:
            raise ApprovalConflict('Order or shipment evidence changed. Submit a fresh proposal.')
        return order, shipment

    def apply_operation(self, row, org, actor, validated):
        order, shipment = validated
        if row.action == PACK:
            shipment = OrderShipment.objects.create(organization=org, order=order, carrier=row.payload['carrier'],
                tracking_number=row.payload['tracking_number'], status=OrderShipment.Status.PREPARING, created_by=actor)
            message = 'Packing and tracking record authorized; awaiting courier handover.'
        else:
            shipment.status = OrderShipment.Status.IN_TRANSIT
            shipment.shipped_at = timezone.now()
            shipment.save(update_fields=['status', 'shipped_at', 'updated_at'])
            order.status = Order.OrderStatus.SHIPPED
            order.save(update_fields=['status', 'updated_at'])
            message = 'Manual courier handover authorized; order marked shipped.'
            from .views import _create_customer_order_notification
            _create_customer_order_notification(order, Order.OrderStatus.SHIPPED, created_by=actor, shipment=shipment)
        OrderActivityEvent.objects.create(organization=org, order=order, event_type=OrderActivityEvent.EventType.SHIPMENT,
            message=message, metadata={'approval_id': row.pk, 'shipment_id': shipment.pk, 'status': shipment.status}, created_by=actor)
        create_audit_log(org, actor, 'CREATE' if row.action == PACK else 'UPDATE', 'OrderShipment', shipment.pk,
            f'{message} Approval #{row.pk}.')
        return shipment.pk


class ShipmentDecisionView(ApprovalDecisionMixin, ShipmentApprovalView):
    pass
