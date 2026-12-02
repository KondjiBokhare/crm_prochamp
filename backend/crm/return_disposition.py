"""Inventory-only disposition of inspected returns, under the common tenant lock."""
import hashlib
import json

from django.conf import settings
from django.db.models import Q, Sum
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import HasCRMPagePermission
from .business_approvals import ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalView, StrictSerializer, _stage
from .inventory_approvals import POLICY, DISPOSITION_ACTION as ACTION, MAX_STOCK, _budget
from .models import Product, StockMovement, SecureReturnInspection, SecureReturnDisposition, OrderActivityEvent
from .return_approvals import INSPECT, enabled as return_enabled, _snapshot as return_snapshot, _matching_approval, InspectionPayload
from .services import create_audit_log


def enabled():
    return bool(getattr(settings, POLICY, False) and return_enabled())


def _snapshot(org_id, return_id, lock=False):
    row, evidence = return_snapshot(org_id, return_id, lock=lock, action=INSPECT, after_inspection=True)
    inspections = SecureReturnInspection.objects.filter(receipt_id=evidence['receipt_id'])
    if lock:
        inspections = inspections.select_for_update()
    inspection = inspections.first()
    if not inspection or SecureReturnDisposition.objects.filter(inspection=inspection).exists():
        raise ApprovalConflict('An undisposed approved inspection is required.')
    proof = inspection.approval
    data = dict(inspection_reference=inspection.reference, identity_reference=inspection.identity_reference,
        saleable_quantity=inspection.saleable_quantity, damaged_quantity=inspection.damaged_quantity,
        hold_quantity=inspection.hold_quantity, findings=inspection.findings, identity_checked=True)
    validator = InspectionPayload(data={'return_id': return_id, 'expected_fingerprint': evidence['fingerprint'], **data})
    if (not validator.is_valid() or not _matching_approval(proof, evidence) or proof.organization_id != org_id
            or proof.module != 'returns' or proof.action != INSPECT or proof.payload.get('status') != 'ITEM_RECEIVED'
            or any(proof.payload.get(k) != v for k,v in data.items())
            or sum(data[k] for k in ('saleable_quantity','damaged_quantity','hold_quantity')) != evidence['received_quantity']):
        raise ApprovalConflict('Inspection evidence or classified quantities do not match approved receipt.')
    products = Product.objects.filter(organization_id=org_id, pk=evidence['product_id'])
    if lock:
        products = products.select_for_update()
    product = products.first()
    if not product or product.stock + inspection.saleable_quantity > MAX_STOCK:
        raise ApprovalConflict('Product or resulting stock requires reconciliation.')
    # Conservative: avoid changing available stock while an unresolved checkout hold exists.
    if inspection.saleable_quantity and product.checkout_lines.filter(allocation__state='HELD').exists():
        raise ApprovalConflict('Reconcile active checkout reservations before restocking.')
    evidence.update(data, inspection_id=inspection.pk, inspection_approval_id=proof.pk,
        sku=product.sku, stock_before=product.stock, stock_after=product.stock+inspection.saleable_quantity,
        product_updated_at=product.updated_at.isoformat())
    # Hash all evidence, excluding the internal return snapshot hash.
    for field in ('fingerprint','description','reason','preferred_resolution'):
        evidence.pop(field, None)
    evidence['fingerprint'] = hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()
    return (row, inspection, product), evidence


class DispositionCapabilitiesView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'inventory'
    def get(self, request):
        active = enabled()
        return Response({'enabled': active, 'stage': _stage(request.user, 'inventory') if active else None})


class DispositionRecordsView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'inventory'
    def get(self, request):
        if not enabled():
            raise NotFound()
        org_id = request.user.organization_id
        targets = request.query_params.get('targets') == '1'
        if targets and _stage(request.user, 'inventory') != 'MAKER':
            raise PermissionDenied('Inventory Maker authority required.')
        if targets:
            qs = SecureReturnInspection.objects.filter(receipt__organization_id=org_id, receipt__item__return_request__organization_id=org_id,
                receipt__item__return_request__status='INSPECTED', disposition__isnull=True).select_related('receipt__item__return_request__order').order_by('-pk')
            search = request.query_params.get('search','').strip()[:80]
            if search:
                qs = qs.filter(Q(receipt__item__return_request__order__order_number__icontains=search) | Q(reference__icontains=search))
        else:
            qs = SecureReturnDisposition.objects.filter(organization_id=org_id, product__organization_id=org_id,
                inspection__receipt__organization_id=org_id, inspection__receipt__item__return_request__organization_id=org_id).select_related('product','inspection__receipt__item__return_request__order').order_by('-pk')
            search = request.query_params.get('search','').strip()[:80]
            if search:
                qs = qs.filter(Q(product__sku__icontains=search) | Q(reference__icontains=search) | Q(inspection__receipt__item__return_request__order__order_number__icontains=search))
        paginator = PageNumberPagination(); paginator.page_size = 25
        page = paginator.paginate_queryset(qs, request, view=self)
        results = []
        for obj in page:
            if targets:
                try:
                    _, evidence = _snapshot(org_id, obj.receipt.item.return_request_id)
                    results.append(evidence)
                except ApprovalConflict:
                    continue
            else:
                ret = obj.inspection.receipt.item.return_request
                results.append({'id':obj.pk,'return_id':ret.pk,'order_number':ret.order.order_number,'product_name':obj.product.name,
                    'sku':obj.product.sku,'reference':obj.reference,'saleable_quantity':obj.saleable_quantity,'damaged_quantity':obj.damaged_quantity,
                    'hold_quantity':obj.hold_quantity,'stock_movement_id':obj.stock_movement_id,'approval_id':obj.approval_id,'created_at':obj.created_at.isoformat()})
        result = paginator.get_paginated_response(results)
        if not targets:
            totals = SecureReturnDisposition.objects.filter(organization_id=org_id, product__organization_id=org_id,
                inspection__receipt__organization_id=org_id).aggregate(saleable=Sum('saleable_quantity'),damaged=Sum('damaged_quantity'),hold=Sum('hold_quantity'))
            result.data['totals'] = {k:v or 0 for k,v in totals.items()}
        return result


class DispositionPayload(StrictSerializer):
    return_id = serializers.IntegerField(min_value=1, max_value=2**63-1)
    expected_fingerprint = serializers.RegexField(r'\A[0-9a-f]{64}\Z')
    disposition_reference = serializers.RegexField(r'\A[A-Za-z0-9][A-Za-z0-9._:/-]{2,119}\Z')
    segregation_confirmed = serializers.BooleanField()
    def validate(self, attrs):
        if self.initial_data.get('segregation_confirmed') is not True:
            raise serializers.ValidationError('Confirm physical segregation and safe release of only inspected saleable units.')
        attrs['disposition_reference'] = attrs['disposition_reference'].upper()
        return attrs


class SubmitDisposition(StrictSerializer):
    action = serializers.ChoiceField(choices=(ACTION,))
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)
    def validate(self, attrs):
        s = DispositionPayload(data=attrs['payload']); s.is_valid(raise_exception=True)
        attrs['payload'] = dict(s.validated_data)
        return attrs


def _attestation(org_id, submitted):
    ref = submitted['disposition_reference']
    if SecureReturnDisposition.objects.filter(organization_id=org_id, reference=ref).exists():
        raise ApprovalConflict('Disposition reference already used.')
    return {'disposition_reference':ref,'segregation_confirmed':True}


class DispositionApprovalView(CategoryApprovalView):
    crm_page_permission = 'inventory'
    policy_setting = POLICY
    actions = (ACTION,)
    submit_serializer = SubmitDisposition
    label = 'return-disposition'
    def initial(self, request, *args, **kwargs):
        if not enabled():
            raise NotFound()
        super().initial(request, *args, **kwargs)
    def prepare_payload(self, action, submitted, org_id):
        _, evidence = _snapshot(org_id, submitted['return_id'], lock=True)
        if evidence['fingerprint'] != submitted['expected_fingerprint']:
            raise ApprovalConflict('Disposition evidence changed. Refresh.')
        evidence.update(_attestation(org_id, submitted))
        _budget(org_id, evidence['received_quantity'], 'MAKER')
        return evidence
    def check_duplicate(self, candidates, action, payload):
        if candidates.filter(Q(payload__return_id=payload['return_id']) | Q(payload__disposition_reference=payload['disposition_reference'])).exists():
            raise ApprovalConflict('A live disposition proposal already exists for this return or reference.')
    def validate_execution(self, row, org_id):
        target, evidence = _snapshot(org_id, row.payload['return_id'], lock=True)
        fields = DispositionPayload(data={'return_id': row.payload['return_id'], 'expected_fingerprint': row.payload['fingerprint'],
            'disposition_reference': row.payload.get('disposition_reference'), 'segregation_confirmed': row.payload.get('segregation_confirmed')})
        if not fields.is_valid():
            raise ApprovalConflict('Stored disposition attestation invalid.')
        evidence.update(_attestation(org_id, fields.validated_data))
        if evidence != row.payload:
            raise ApprovalConflict('Disposition snapshot changed. Submit a fresh proposal.')
        return target
    def check_decision_budget(self, row, org_id, stage, validated):
        _budget(org_id, row.payload['received_quantity'], stage)
    def apply_operation(self, row, org, actor, validated):
        ret, inspection, product = validated
        p = row.payload
        movement = None
        if p['saleable_quantity']:
            product.stock = p['stock_after']
            product.save(update_fields=['stock','updated_at'])
            movement = StockMovement.objects.create(organization=org, product=product, actor=actor,
                movement_type=StockMovement.MovementType.RETURN, quantity_delta=p['saleable_quantity'],
                stock_before=p['stock_before'], stock_after=p['stock_after'], reason=f'Approved return disposition #{row.pk}; return #{ret.pk}.')
        disposition = SecureReturnDisposition.objects.create(organization=org, product=product, inspection=inspection, approval=row, stock_movement=movement,
            reference=p['disposition_reference'], saleable_quantity=p['saleable_quantity'], damaged_quantity=p['damaged_quantity'], hold_quantity=p['hold_quantity'])
        OrderActivityEvent.objects.create(organization=org, order=ret.order, event_type=OrderActivityEvent.EventType.RETURN,
            message='Returned inventory disposition authorized; financial resolution remains separate.', metadata={'return_request_id':ret.pk,'disposition_id':disposition.pk,'approval_id':row.pk}, created_by=actor)
        create_audit_log(org, actor, 'CREATE', 'SecureReturnDisposition', disposition.pk,
            f'Approval #{row.pk}: saleable {p["saleable_quantity"]}, damaged {p["damaged_quantity"]}, quarantine {p["hold_quantity"]}.')
        return disposition.pk


class DispositionDecisionView(ApprovalDecisionMixin, DispositionApprovalView):
    pass
