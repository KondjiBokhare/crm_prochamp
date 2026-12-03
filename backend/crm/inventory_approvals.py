"""Manual inventory adjustments; never execute a return or order transition here."""
from datetime import timedelta

from django.conf import settings
from django.db.models import Count, Q, Sum
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import ValidationError, PermissionDenied, NotFound
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.permissions import HasCRMPagePermission
from .business_approvals import (
    ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalCapabilitiesView,
    CategoryApprovalView, StrictSerializer, _stage,
)
from .models import BusinessApprovalRequest as Approval, Product, StockMovement
from .services import create_audit_log

# Reuse the catalogue policy so direct product stock edits cannot bypass inventory.
POLICY = 'PRODUCT_CREATE_APPROVAL_REQUIRED'
ACTION = 'ADJUST_STOCK'
DISPOSITION_ACTION = 'DISPOSE_INSPECTED_RETURN'
MAX_STOCK = 1_000_000
MAX_DELTA = 10_000
HOURLY_UNITS = 10_000
DIRECTIONS = {'RESTOCK': ('ADD',), 'DAMAGE': ('REMOVE',),
              'COUNT_CORRECTION': ('SET',), 'ADJUSTMENT': ('ADD', 'REMOVE')}


def require_inventory_workflow():
    if getattr(settings, POLICY):
        raise ApprovalConflict('Manual stock adjustments require independent approval. Use /api/crm/approvals/inventory/.')


class InventoryProposal(StrictSerializer):
    product_id = serializers.IntegerField(min_value=1)
    expected_updated_at = serializers.DateTimeField()
    expected_stock = serializers.IntegerField(min_value=0)
    direction = serializers.ChoiceField(choices=('ADD', 'REMOVE', 'SET'))
    quantity = serializers.IntegerField(min_value=0, max_value=MAX_STOCK)
    movement_type = serializers.ChoiceField(choices=tuple(DIRECTIONS))

    def validate(self, attrs):
        if attrs['direction'] not in DIRECTIONS[attrs['movement_type']]:
            raise ValidationError({'movement_type': 'Movement type and direction do not match.'})
        if attrs['direction'] != 'SET' and attrs['quantity'] == 0:
            raise ValidationError({'quantity': 'Enter a positive quantity.'})
        attrs['expected_updated_at'] = attrs['expected_updated_at'].isoformat()
        return attrs


class SubmitInventoryProposal(StrictSerializer):
    action = serializers.ChoiceField(choices=(ACTION,), default=ACTION)
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)

    def validate(self, attrs):
        serializer = InventoryProposal(data=attrs['payload'])
        serializer.is_valid(raise_exception=True)
        attrs['payload'] = dict(serializer.validated_data)
        return attrs


def _snapshot(submitted, org_id):
    product = Product.objects.select_for_update().filter(pk=submitted['product_id'], organization_id=org_id).first()
    if not product or product.updated_at != parse_datetime(submitted['expected_updated_at']) or product.stock != submitted['expected_stock']:
        raise ApprovalConflict('Product unavailable or stock/version changed. Refresh and submit a new proposal.')
    # Stock now means available-to-sell. Freeze manual adjustments during a hold
    # so a physical count cannot accidentally reintroduce reserved units.
    if product.checkout_lines.filter(allocation__state='HELD').exists():
        raise ApprovalConflict('Release or reconcile the active checkout reservation before a manual stock adjustment.')
    before, amount, direction = product.stock, submitted['quantity'], submitted['direction']
    after = before + amount if direction == 'ADD' else before - amount if direction == 'REMOVE' else amount
    delta = after - before
    if not 0 <= after <= MAX_STOCK or not 0 < abs(delta) <= MAX_DELTA:
        raise ValidationError({'quantity': 'Resulting stock must be 0–1000000; change must be 1–10000 units.'})
    return product, {**submitted, 'name': product.name, 'sku': product.sku,
                     'stock_before': before, 'stock_after': after, 'quantity_delta': delta}


def _budget(org_id, delta, stage):
    # All callers hold the same organization row lock as the catalogue engine.
    rows = Approval.objects.filter(organization_id=org_id, module='inventory', action__in=(ACTION, DISPOSITION_ACTION))
    cutoff = timezone.now() - timedelta(hours=1)
    if stage == 'MAKER':
        rows = rows.filter(created_at__gt=cutoff)
    elif stage == 'REVIEWER':
        rows = rows.filter(reviewed_at__gt=cutoff)
    else:
        rows = rows.filter(status=Approval.Status.APPLIED, decided_at__gt=cutoff)
    used = sum(p['received_quantity'] if action == DISPOSITION_ACTION else abs(p['quantity_delta'])
               for action, p in rows.values_list('action', 'payload'))
    if used + abs(delta) > HOURLY_UNITS:
        raise ApprovalConflict(f'Manual inventory {stage.lower()} budget exceeded: {HOURLY_UNITS} absolute units per organization per rolling hour.')


class InventoryApprovalCapabilitiesView(CategoryApprovalCapabilitiesView):
    crm_page_permission = 'inventory'
    policy_setting = POLICY


class InventorySummaryView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'inventory'

    def get(self, request):
        totals = Product.objects.filter(organization_id=request.user.organization_id).aggregate(
            products=Count('pk'), units=Sum('stock'),
            low_stock=Count('pk', filter=Q(status=Product.ProductStatus.ACTIVE, stock__lte=5)))
        return Response({**totals, 'units': totals['units'] or 0})


class InventoryApprovalTargetsView(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'inventory'

    def get(self, request):
        if not getattr(settings, POLICY):
            raise NotFound()
        if _stage(request.user, 'inventory') != 'MAKER':
            raise PermissionDenied('Inventory Maker authority is required.')
        search = request.query_params.get('search', '').strip()[:120]
        rows = Product.objects.filter(organization_id=request.user.organization_id)
        if search:
            rows = rows.filter(Q(name__icontains=search) | Q(sku__icontains=search))
        rows = rows.order_by('name', 'pk').values('id', 'name', 'sku', 'stock', 'status', 'updated_at')
        paginator = PageNumberPagination()
        paginator.page_size = 50
        page = paginator.paginate_queryset(rows, request, view=self)
        return paginator.get_paginated_response([{**row, 'updated_at': row['updated_at'].isoformat()} for row in page])


class InventoryApprovalView(CategoryApprovalView):
    crm_page_permission = 'inventory'
    policy_setting = POLICY
    actions = (ACTION,)
    submit_serializer = SubmitInventoryProposal
    label = 'inventory'

    def prepare_payload(self, action, submitted, org_id):
        _, snapshot = _snapshot(submitted, org_id)
        _budget(org_id, snapshot['quantity_delta'], 'MAKER')
        return snapshot

    def check_duplicate(self, candidates, action, payload):
        if candidates.filter(payload__product_id=payload['product_id']).exists():
            raise ApprovalConflict('A live inventory proposal already exists for this product.')

    def validate_execution(self, row, org_id):
        submitted = {key: row.payload[key] for key in InventoryProposal().fields}
        serializer = InventoryProposal(data=submitted)
        serializer.is_valid(raise_exception=True)
        product, snapshot = _snapshot(dict(serializer.validated_data), org_id)
        if snapshot != row.payload:
            raise ApprovalConflict('Inventory snapshot changed. Submit a fresh proposal.')
        return product

    def check_decision_budget(self, row, org_id, stage, validated):
        _budget(org_id, row.payload['quantity_delta'], stage)

    def apply_operation(self, row, org, actor, validated):
        product, p = validated, row.payload
        product.stock = p['stock_after']
        product.save(update_fields=['stock', 'updated_at'])
        movement = StockMovement.objects.create(organization=org, product=product, actor=actor,
            movement_type=p['movement_type'], quantity_delta=p['quantity_delta'],
            stock_before=p['stock_before'], stock_after=p['stock_after'], reason=row.maker_reason)
        create_audit_log(org, actor, 'UPDATE', 'Inventory', movement.pk,
            f'Stock {product.sku}: {p["stock_before"]} -> {p["stock_after"]}; approval request #{row.pk}.')
        return movement.pk


class InventoryApprovalDecisionView(ApprovalDecisionMixin, InventoryApprovalView):
    pass
