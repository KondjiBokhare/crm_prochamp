"""Product creation adapter for the shared three-person approval workflow.

Only validated, immutable product proposals may reach this executor.
Pricing has its own proposal action; SKU changes and stock adjustments remain separate workflows.
"""
from datetime import timedelta
from decimal import Decimal
import json
from django.utils.dateparse import parse_datetime
from django.utils import timezone
from urllib.parse import urlsplit

from django.conf import settings
from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from .business_approvals import (
    ACTION, STATUS_ACTION, ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalCapabilitiesView,
    CategoryApprovalView, StrictSerializer,
)
from .models import BusinessApprovalRequest as Approval, Category, Product, StockMovement
from .services import create_audit_log


EDIT_ACTION = 'UPDATE_DETAILS'
BULK_ACTION = 'BULK_CREATE'
PRICE_ACTION = 'SET_PRICE'
BULK_MAX_ROWS = 100
BULK_MAX_STOCK = 100000
BULK_MAX_BYTES = 256 * 1024
# Tenant-wide rolling cap, separately at submission, review and final execution.
BULK_HOURLY_ROWS = 100


def require_product_creation_workflow():
    if settings.PRODUCT_CREATE_APPROVAL_REQUIRED:
        raise ApprovalConflict('Product changes require independent approval. Use /api/crm/approvals/products/. Stock adjustment approval is not available yet.')


class ProductImageURL(serializers.URLField):
    def to_internal_value(self, data):
        value = super().to_internal_value(data)
        parsed = urlsplit(value)
        if parsed.scheme.lower() not in ('http', 'https') or parsed.username or parsed.password:
            raise ValidationError('Use a public HTTP or HTTPS image URL without credentials.')
        return value


class ProductCreationPayload(StrictSerializer):
    name = serializers.CharField(max_length=200)
    sku = serializers.CharField(max_length=64)
    brand = serializers.CharField(max_length=120)
    category_id = serializers.IntegerField(min_value=1)
    subcategory = serializers.CharField(max_length=120, allow_blank=True, default='')
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    mrp = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'), allow_null=True, default=None)
    stock = serializers.IntegerField(min_value=0, max_value=100000, default=0)
    status = serializers.ChoiceField(choices=Product.ProductStatus.choices, default=Product.ProductStatus.DRAFT)
    images = serializers.ListField(child=ProductImageURL(max_length=2048), max_length=5, default=list)
    short_description = serializers.CharField(max_length=4000, allow_blank=True, default='')
    specs = serializers.CharField(max_length=8000, allow_blank=True, default='')
    highlights = serializers.ListField(child=serializers.CharField(max_length=300), max_length=20, default=list)
    tags = serializers.ListField(child=serializers.CharField(max_length=80), max_length=20, default=list)

    def validate(self, attrs):
        if attrs['mrp'] is not None and attrs['mrp'] < attrs['price']:
            raise ValidationError({'mrp': 'MRP cannot be lower than the selling price.'})
        # Canonical exact decimal strings, suitable for JSON storage/fingerprints.
        attrs['price'] = format(attrs['price'], '.2f')
        if attrs['mrp'] is not None:
            attrs['mrp'] = format(attrs['mrp'], '.2f')
        return attrs


class ProductDetailsChanges(StrictSerializer):
    name = serializers.CharField(max_length=200, required=False)
    brand = serializers.CharField(max_length=120, required=False)
    category_id = serializers.IntegerField(min_value=1, required=False)
    subcategory = serializers.CharField(max_length=120, allow_blank=True, required=False)
    images = serializers.ListField(child=ProductImageURL(max_length=2048), max_length=5, required=False)
    short_description = serializers.CharField(max_length=4000, allow_blank=True, required=False)
    specs = serializers.CharField(max_length=8000, allow_blank=True, required=False)
    highlights = serializers.ListField(child=serializers.CharField(max_length=300), max_length=20, required=False)
    tags = serializers.ListField(child=serializers.CharField(max_length=80), max_length=20, required=False)

    def validate(self, attrs):
        if not attrs:
            raise ValidationError({'changes': 'At least one changed field is required.'})
        return attrs


class ProductChangeTarget(StrictSerializer):
    product_id = serializers.IntegerField(min_value=1)
    expected_updated_at = serializers.DateTimeField()


class ProductDetailsProposal(ProductChangeTarget):
    changes = ProductDetailsChanges()


class ProductStatusProposal(ProductChangeTarget):
    status = serializers.ChoiceField(choices=Product.ProductStatus.choices)


class ProductPriceProposal(ProductChangeTarget):
    price = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'))
    mrp = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'), allow_null=True)

    def validate(self, attrs):
        if attrs['mrp'] is not None and attrs['mrp'] < attrs['price']:
            raise ValidationError({'mrp': 'MRP cannot be lower than the selling price.'})
        attrs['price'] = format(attrs['price'], '.2f')
        if attrs['mrp'] is not None:
            attrs['mrp'] = format(attrs['mrp'], '.2f')
        return attrs


class BulkProductPayload(StrictSerializer):
    products = serializers.ListField(child=serializers.DictField(), min_length=1, max_length=BULK_MAX_ROWS)

    def validate(self, attrs):
        if len(json.dumps(attrs, ensure_ascii=True, separators=(',', ':')).encode('utf-8')) > BULK_MAX_BYTES:
            raise ValidationError({'products': 'Batch exceeds 256 KiB.'})
        rows, errors, seen = [], {}, set()
        for index, raw in enumerate(attrs['products'], start=1):
            serializer = ProductCreationPayload(data=raw)
            if not serializer.is_valid():
                errors[str(index)] = serializer.errors
                continue
            data = dict(serializer.validated_data)
            key = data['sku'].casefold()
            if key in seen:
                errors[str(index)] = {'sku': ['Duplicate SKU within this batch.']}
            seen.add(key)
            rows.append(data)
        if errors:
            raise ValidationError({'products': errors})
        if sum(row['stock'] for row in rows) > BULK_MAX_STOCK:
            raise ValidationError({'products': 'Total opening stock exceeds 100000 units.'})
        normalized = {'products': rows}
        if len(json.dumps(normalized, ensure_ascii=True, separators=(',', ':')).encode('utf-8')) > BULK_MAX_BYTES:
            raise ValidationError({'products': 'Normalized batch exceeds 256 KiB.'})
        return normalized


class SubmitProductProposal(StrictSerializer):
    action = serializers.ChoiceField(choices=(ACTION, EDIT_ACTION, STATUS_ACTION, BULK_ACTION, PRICE_ACTION), default=ACTION)
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)

    def validate(self, attrs):
        cls = {ACTION: ProductCreationPayload, EDIT_ACTION: ProductDetailsProposal,
               STATUS_ACTION: ProductStatusProposal, BULK_ACTION: BulkProductPayload, PRICE_ACTION: ProductPriceProposal}[attrs['action']]
        serializer = cls(data=attrs['payload'])
        serializer.is_valid(raise_exception=True)
        data = dict(serializer.validated_data)
        if 'expected_updated_at' in data:
            data['expected_updated_at'] = data['expected_updated_at'].isoformat()
        attrs['payload'] = data
        return attrs


def _product_change_snapshot(action, submitted, org_id):
    product = Product.objects.select_for_update().filter(pk=submitted['product_id'], organization_id=org_id).first()
    if not product or product.updated_at != parse_datetime(submitted['expected_updated_at']):
        raise ApprovalConflict('Product unavailable or changed. Refresh and submit a new proposal.')
    if action == PRICE_ACTION:
        # Keep both prices in the immutable evidence, even if one is unchanged.
        changes = {field: submitted[field] for field in ('price', 'mrp')}
        before = {field: format(getattr(product, field), '.2f') if getattr(product, field) is not None else None
                  for field in changes}
        if before == changes:
            raise ValidationError({'price': 'Requested prices must differ from current prices.'})
    else:
        changes = dict(submitted['changes']) if action == EDIT_ACTION else {'status': submitted['status']}
        before = {field: getattr(product, field) for field in changes}
        changes = {field: value for field, value in changes.items() if before[field] != value}
        if not changes:
            raise ValidationError({'changes': 'Requested values must differ from current values.'})
        before = {field: before[field] for field in changes}
    category = Category.objects.select_for_update().filter(
        pk=changes.get('category_id', product.category_id), organization_id=org_id).first()
    if not category or (changes.get('status', product.status) == Product.ProductStatus.ACTIVE and not category.is_active):
        raise ApprovalConflict('Product requires an available category; active products require an active category.')
    snapshot = {'product_id': product.pk, 'name': product.name, 'sku': product.sku,
                'expected_updated_at': product.updated_at.isoformat(), 'before': before, 'changes': changes,
                'category_id': category.pk, 'category_name': category.name,
                'category_updated_at': category.updated_at.isoformat()}
    return product, snapshot


def _validated_product(payload, org_id):
    serializer = ProductCreationPayload(data=payload)
    serializer.is_valid(raise_exception=True)
    data = dict(serializer.validated_data)
    category = Category.objects.select_for_update().filter(pk=data['category_id'], organization_id=org_id).first()
    if not category:
        raise ApprovalConflict('Category is unavailable in this organization.')
    if data['status'] == Product.ProductStatus.ACTIVE and not category.is_active:
        raise ApprovalConflict('An active product requires an active category.')
    if Product.objects.filter(organization_id=org_id, sku__iexact=data['sku']).exists():
        raise ApprovalConflict('A product with this SKU already exists.')
    return data, category


def _creation_snapshot(payload, org_id):
    data, category = _validated_product(payload, org_id)
    return {**data, 'category_name': category.name, 'category_updated_at': category.updated_at.isoformat()}


def _revalidate_creation(payload, org_id):
    payload = dict(payload)
    name = payload.pop('category_name', None)
    updated_at = payload.pop('category_updated_at', None)
    data, category = _validated_product(payload, org_id)
    if name != category.name or updated_at != category.updated_at.isoformat():
        raise ApprovalConflict('Product category changed since submission. Create a fresh proposal.')
    return data


def _bulk_budget(org_id, count, stage):
    # Caller holds the organization row lock. Count immutable successful
    # proposals in the same tenant; changing actors cannot bypass the budget.
    rows = Approval.objects.filter(organization_id=org_id, module='products', action=BULK_ACTION)
    cutoff = timezone.now() - timedelta(hours=1)
    if stage == 'MAKER':
        rows = rows.filter(created_at__gt=cutoff)
    elif stage == 'REVIEWER':
        rows = rows.filter(reviewed_at__gt=cutoff)
    else:
        rows = rows.filter(status=Approval.Status.APPLIED, decided_at__gt=cutoff)
    used = sum(len(payload['products']) for payload in rows.values_list('payload', flat=True))
    if used + count > BULK_HOURLY_ROWS:
        raise ApprovalConflict(f'Bulk {stage.lower()} budget exceeded: maximum {BULK_HOURLY_ROWS} records per organization per rolling hour.')


def _create_product(row, org, actor, data):
    try:
        with transaction.atomic():
            product = Product.objects.create(organization=org, **data)
    except IntegrityError:
        raise ApprovalConflict('Product creation conflicts with existing data.') from None
    if product.stock:
        StockMovement.objects.create(organization=org, product=product, actor=actor,
            movement_type=StockMovement.MovementType.RESTOCK, quantity_delta=product.stock,
            stock_before=0, stock_after=product.stock,
            reason=f'Opening stock approved through request #{row.pk}.')
    create_audit_log(org, actor, 'CREATE', 'Product', product.pk,
        f'Created through approval request #{row.pk}.')
    return product.pk


class ProductApprovalCapabilitiesView(CategoryApprovalCapabilitiesView):
    crm_page_permission = 'products'
    policy_setting = 'PRODUCT_CREATE_APPROVAL_REQUIRED'

    def get(self, request):
        response = super().get(request)
        if response.data['stage'] == 'MAKER':
            response.data['categories'] = [
                {'id': row['id'], 'name': row['name'], 'active': row['is_active']}
                for row in Category.objects.filter(organization_id=request.user.organization_id)
                    .order_by('name', 'pk').values('id', 'name', 'is_active')
            ]
        return response


class ProductApprovalView(CategoryApprovalView):
    crm_page_permission = 'products'
    policy_setting = 'PRODUCT_CREATE_APPROVAL_REQUIRED'
    actions = (ACTION, EDIT_ACTION, STATUS_ACTION, BULK_ACTION, PRICE_ACTION)
    submit_serializer = SubmitProductProposal
    label = 'product'

    def prepare_payload(self, action, submitted, org_id):
        if action == BULK_ACTION:
            _bulk_budget(org_id, len(submitted['products']), 'MAKER')
            rows = []
            for index, data in enumerate(submitted['products'], start=1):
                try:
                    rows.append(_creation_snapshot(data, org_id))
                except ApprovalConflict as exc:
                    raise ApprovalConflict(f'Product row {index}: {exc.detail}') from None
            return {'products': rows}
        if action != ACTION:
            return _product_change_snapshot(action, submitted, org_id)[1]
        return _creation_snapshot(submitted, org_id)

    def check_duplicate(self, candidates, action, payload):
        if action in (EDIT_ACTION, STATUS_ACTION, PRICE_ACTION):
            if candidates.filter(action__in=(EDIT_ACTION, STATUS_ACTION, PRICE_ACTION), payload__product_id=payload['product_id']).exists():
                raise ApprovalConflict('A live change proposal already exists for this product.')
            return
        incoming = payload['products'] if action == BULK_ACTION else [payload]
        incoming_skus = {p['sku'].casefold() for p in incoming}
        for existing_action, existing in candidates.filter(action__in=(ACTION, BULK_ACTION)).values_list('action', 'payload'):
            products = existing['products'] if existing_action == BULK_ACTION else [existing]
            if incoming_skus.intersection(p['sku'].casefold() for p in products):
                raise ApprovalConflict('A live product proposal already exists for one or more SKUs.')

    def validate_execution(self, row, org_id):
        payload = dict(row.payload)
        if row.action == BULK_ACTION:
            rows = payload['products']
            # Revalidate every row, including size, duplicates and aggregate stock.
            original = [{k: v for k, v in p.items() if k not in ('category_name', 'category_updated_at')} for p in rows]
            serializer = BulkProductPayload(data={'products': original})
            serializer.is_valid(raise_exception=True)
            validated = []
            for index, data in enumerate(rows, start=1):
                try:
                    validated.append(_revalidate_creation(data, org_id))
                except ApprovalConflict as exc:
                    raise ApprovalConflict(f'Product row {index}: {exc.detail}') from None
            return validated
        if row.action != ACTION:
            submitted = {'product_id': payload['product_id'], 'expected_updated_at': payload['expected_updated_at']}
            if row.action == EDIT_ACTION:
                submitted['changes'] = payload['changes']
            elif row.action == PRICE_ACTION:
                submitted.update({field: payload['changes'][field] for field in ('price', 'mrp')})
            else:
                submitted['status'] = payload['changes']['status']
            cls = {EDIT_ACTION: ProductDetailsProposal, STATUS_ACTION: ProductStatusProposal,
                   PRICE_ACTION: ProductPriceProposal}[row.action]
            serializer = cls(data=submitted)
            serializer.is_valid(raise_exception=True)
            data = dict(serializer.validated_data)
            data['expected_updated_at'] = data['expected_updated_at'].isoformat()
            product, snapshot = _product_change_snapshot(row.action, data, org_id)
            if snapshot != payload:
                raise ApprovalConflict('Product or category changed since submission. Create a fresh proposal.')
            return product
        return _revalidate_creation(payload, org_id)

    def check_decision_budget(self, row, org_id, stage, validated):
        if row.action == BULK_ACTION:
            _bulk_budget(org_id, len(validated), stage)

    def apply_operation(self, row, org, actor, validated):
        if row.action == BULK_ACTION:
            # The outer approval transaction encloses every product, stock and audit write.
            for data in validated:
                _create_product(row, org, actor, data)
            # A batch has no single Product ID; audit rows link each product to the request.
            return None
        if row.action != ACTION:
            product = validated
            changes = row.payload['changes']
            for field, value in changes.items():
                setattr(product, field, value)
            product.save(update_fields=[*changes, 'updated_at'])
            create_audit_log(org, actor, 'UPDATE', 'Product', product.pk,
                f'Changed {", ".join(sorted(changes))} through approval request #{row.pk}.')
            return product.pk
        return _create_product(row, org, actor, validated)


class ProductApprovalDecisionView(ApprovalDecisionMixin, ProductApprovalView):
    pass
