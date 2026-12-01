"""Independent CRM coupon configuration; redemption remains order-owned."""
from decimal import Decimal
from datetime import timedelta

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from .business_approvals import (ApprovalConflict, ApprovalDecisionMixin,
    CategoryApprovalCapabilitiesView, CategoryApprovalView, StrictSerializer)
from .models import DiscountCoupon
from .services import create_audit_log

POLICY = 'COUPON_APPROVAL_REQUIRED'
CREATE, EDIT, STATUS = 'CREATE', 'UPDATE_DETAILS', 'SET_STATUS'
MAX_PER_USE = Decimal('10000')
MAX_EXPOSURE = Decimal('100000')


def require_coupon_workflow():
    if getattr(settings, POLICY, False):
        raise ApprovalConflict('Coupon changes require independent approval. Use /api/crm/approvals/coupons/. Permanent deletion is disabled.')


class Terms(StrictSerializer):
    name = serializers.CharField(max_length=120)
    discount_type = serializers.ChoiceField(choices=('PERCENT','FIXED'))
    value = serializers.DecimalField(max_digits=10, decimal_places=2, min_value=Decimal('0.01'))
    min_order_value = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0'), default=Decimal('0'))
    max_discount = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0.01'), allow_null=True, default=None)
    starts_at = serializers.DateTimeField(allow_null=True, default=None)
    ends_at = serializers.DateTimeField()
    usage_limit = serializers.IntegerField(min_value=1, max_value=1000)

    def validate(self, attrs):
        per_use = attrs['value']
        if attrs['discount_type'] == 'PERCENT':
            if per_use > 100 or attrs['max_discount'] is None:
                raise ValidationError({'max_discount':'Percentage must be at most 100 and requires a monetary cap.'})
            per_use = attrs['max_discount']
        elif attrs['max_discount'] is not None:
            raise ValidationError({'max_discount':'Fixed discounts use their value as the cap; leave maximum discount blank.'})
        if per_use > MAX_PER_USE or per_use * attrs['usage_limit'] > MAX_EXPOSURE:
            raise ValidationError({'usage_limit':'Maximum ₹10,000 per use and ₹100,000 theoretical lifetime discount per coupon.'})
        now = timezone.now()
        if attrs['ends_at'] <= now or attrs['ends_at'] > now + timedelta(days=90) or (attrs['starts_at'] and attrs['starts_at'] >= attrs['ends_at']):
            raise ValidationError({'ends_at':'End must be in the next 90 days and after the start.'})
        return attrs


class CreateTerms(Terms):
    code = serializers.RegexField(r'^[A-Za-z0-9_-]+$', max_length=32)
    is_active = serializers.BooleanField(default=False)

    def validate_code(self, code):
        return code.upper()


class Target(StrictSerializer):
    coupon_id = serializers.IntegerField(min_value=1)
    expected_updated_at = serializers.DateTimeField()


class EditTarget(Target):
    terms = Terms()


class StatusTarget(Target):
    is_active = serializers.BooleanField()


def json_fields(data):
    return {k: (format(v, '.2f') if isinstance(v, Decimal) else v.isoformat() if hasattr(v, 'isoformat') else v) for k,v in data.items()}


def validate_payload(action, data):
    cls = {CREATE: CreateTerms, EDIT: EditTarget, STATUS: StatusTarget}[action]
    serializer = cls(data=data)
    serializer.is_valid(raise_exception=True)
    normalized = json_fields(serializer.validated_data)
    if action == EDIT:
        normalized['terms'] = json_fields(normalized['terms'])
    return normalized


class SubmitCoupon(StrictSerializer):
    action = serializers.ChoiceField(choices=(CREATE, EDIT, STATUS))
    payload = serializers.DictField()
    reason = serializers.CharField(max_length=500)

    def validate(self, attrs):
        attrs['payload'] = validate_payload(attrs['action'], attrs['payload'])
        return attrs


def _terms(coupon):
    return json_fields({key:getattr(coupon,key) for key in Terms().fields})


def _snapshot(action, submitted, org_id):
    if action == CREATE:
        if DiscountCoupon.objects.filter(organization_id=org_id, code__iexact=submitted['code']).exists():
            raise ApprovalConflict('Coupon code already exists.')
        return None, {'code':submitted['code'], 'before':None, 'after':submitted}
    coupon = DiscountCoupon.objects.select_for_update().filter(pk=submitted['coupon_id'], organization_id=org_id).first()
    if coupon is None or coupon.updated_at != parse_datetime(submitted['expected_updated_at']):
        raise ApprovalConflict('Coupon unavailable or changed. Refresh and submit a new request.')
    before = {**_terms(coupon),'is_active':coupon.is_active,'code':coupon.code}
    after = dict(before)
    if action == EDIT:
        after.update(submitted['terms'])
    else:
        after['is_active'] = submitted['is_active']
    if before == after:
        raise ValidationError({'payload':'No changes requested.'})
    # Allow disabling even expired or legacy unlimited coupons. Enabling/editing
    # must satisfy the new bounded terms; do not change the redemption count.
    if action == EDIT or after['is_active']:
        serializer = Terms(data={key:after[key] for key in Terms().fields})
        serializer.is_valid(raise_exception=True)
        if after['usage_limit'] < coupon.used_count or (after['is_active'] and after['usage_limit'] <= coupon.used_count):
            raise ApprovalConflict('Usage limit is incompatible with existing redemptions.')
    return coupon, {'coupon_id':coupon.pk,'expected_updated_at':coupon.updated_at.isoformat(),
        'code':coupon.code,'used_count':coupon.used_count,'before':before,'after':after}


class CouponApprovalCapabilitiesView(CategoryApprovalCapabilitiesView):
    crm_page_permission = 'coupons'
    policy_setting = POLICY


class CouponApprovalView(CategoryApprovalView):
    crm_page_permission = 'coupons'
    policy_setting = POLICY
    actions = (CREATE,EDIT,STATUS)
    submit_serializer = SubmitCoupon
    label = 'coupon'

    def prepare_payload(self, action, submitted, org_id):
        return _snapshot(action,submitted,org_id)[1]

    def check_duplicate(self, candidates, action, payload):
        if candidates.filter(payload__code__iexact=payload['code']).exists():
            raise ApprovalConflict('A live proposal already exists for this coupon code.')

    def validate_execution(self, row, org_id):
        p = row.payload
        if row.action == CREATE:
            data = p['after']
        else:
            data = {k:p[k] for k in ('coupon_id','expected_updated_at')}
            if row.action == EDIT:
                data['terms'] = {k:p['after'][k] for k in Terms().fields}
            else:
                data['is_active'] = p['after']['is_active']
        coupon, snapshot = _snapshot(row.action,validate_payload(row.action,data),org_id)
        if snapshot != p:
            raise ApprovalConflict('Coupon snapshot changed. Submit a new request.')
        return coupon

    def apply_operation(self,row,org,actor,validated):
        if row.action == CREATE:
            serializer = CreateTerms(data=row.payload['after']); serializer.is_valid(raise_exception=True)
            try:
                with transaction.atomic():
                    coupon = DiscountCoupon.objects.create(organization=org,created_by=row.maker,**serializer.validated_data)
            except IntegrityError:
                raise ApprovalConflict('Coupon code already exists.') from None
        else:
            coupon = validated
            if row.action == EDIT:
                serializer = Terms(data={k:row.payload['after'][k] for k in Terms().fields}); serializer.is_valid(raise_exception=True)
                changes = serializer.validated_data
            else:
                changes = {'is_active':row.payload['after']['is_active']}
            for k,v in changes.items(): setattr(coupon,k,v)
            coupon.save(update_fields=[*changes,'updated_at'])
        create_audit_log(org,actor,'CREATE' if row.action == CREATE else 'UPDATE','DiscountCoupon',coupon.pk,
            f'Coupon {row.action} through approval request #{row.pk}.')
        return coupon.pk


class CouponApprovalDecisionView(ApprovalDecisionMixin,CouponApprovalView):
    pass
