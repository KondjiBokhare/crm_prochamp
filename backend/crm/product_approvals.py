"""Product creation adapter for the shared three-person approval workflow.

Only validated, immutable product proposals may reach this executor. Product
modification, status transitions and approved bulk imports are separate adapters.
"""
from decimal import Decimal
from urllib.parse import urlsplit

from django.conf import settings
from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from .business_approvals import (
    ACTION, ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalCapabilitiesView,
    CategoryApprovalView, StrictSerializer,
)
from .models import Category, Product, StockMovement
from .services import create_audit_log


def require_product_creation_workflow():
    if settings.PRODUCT_CREATE_APPROVAL_REQUIRED:
        raise ApprovalConflict('Product creation requires independent approval. Use /api/crm/approvals/products/. Bulk creation approval is not available yet.')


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


class SubmitProductProposal(StrictSerializer):
    action = serializers.ChoiceField(choices=(ACTION,), default=ACTION)
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)

    def validate_payload(self, payload):
        serializer = ProductCreationPayload(data=payload)
        serializer.is_valid(raise_exception=True)
        return dict(serializer.validated_data)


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
    actions = (ACTION,)
    submit_serializer = SubmitProductProposal
    label = 'product'

    def prepare_payload(self, action, submitted, org_id):
        data, category = _validated_product(submitted, org_id)
        return {**data, 'category_name': category.name, 'category_updated_at': category.updated_at.isoformat()}

    def check_duplicate(self, candidates, action, payload):
        if candidates.filter(action=ACTION, payload__sku__iexact=payload['sku']).exists():
            raise ApprovalConflict('A live product proposal already exists for this SKU.')

    def validate_execution(self, row, org_id):
        payload = dict(row.payload)
        name = payload.pop('category_name', None)
        updated_at = payload.pop('category_updated_at', None)
        data, category = _validated_product(payload, org_id)
        if name != category.name or updated_at != category.updated_at.isoformat():
            raise ApprovalConflict('Product category changed since submission. Create a fresh proposal.')
        return data

    def apply_operation(self, row, org, actor, validated):
        try:
            with transaction.atomic():
                product = Product.objects.create(organization=org, **validated)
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


class ProductApprovalDecisionView(ApprovalDecisionMixin, ProductApprovalView):
    pass
