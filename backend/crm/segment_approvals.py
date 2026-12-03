"""Independent creation of rule-based customer segments; no campaign dispatch."""
from django.conf import settings
from django.db import IntegrityError, transaction
from rest_framework import serializers
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.permissions import HasCRMPagePermission
from .business_approvals import ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalView, StrictSerializer, _stage
from .campaign_approvals import digest
from .models import Segment
from .services import create_audit_log

MODULE = 'segments'
POLICY = 'SEGMENT_APPROVAL_REQUIRED'
CREATE = 'CREATE_SEGMENT'
RULES = {
    'all': {'field': 'is_active', 'operator': 'equals', 'value': True},
    'high-value': {'field': 'total_spent', 'operator': 'gte', 'value': '50000'},
    'repeat': {'field': 'total_orders', 'operator': 'gte', 'value': 2},
    'inactive': {'field': 'is_active', 'operator': 'equals', 'value': False},
    'new': {'field': 'lifecycle_stage', 'operator': 'equals', 'value': 'LEAD'},
}
MAX_MEMBERS = 10000


def require_workflow():
    if getattr(settings, POLICY, False):
        raise ApprovalConflict('Segment creation requires independent approval. Editing and deleting existing segments are unavailable under this policy.')


class Details(StrictSerializer):
    name = serializers.CharField(max_length=150)
    description = serializers.CharField(max_length=1000, allow_blank=True, default='')
    rule = serializers.ChoiceField(choices=tuple(RULES))
    is_active = serializers.BooleanField(default=True)


class Submit(StrictSerializer):
    action = serializers.ChoiceField(choices=(CREATE,))
    payload = Details()
    reason = serializers.CharField(min_length=10, max_length=500)


def membership(org_id, details):
    # Reuse the exact tenant-scoped rule evaluator used by the preview endpoint.
    from .views import get_dynamic_segment_customers
    segment = Segment(organization_id=org_id, rules={'match': 'all', 'conditions': [RULES[details['rule']]]})
    ids = list(get_dynamic_segment_customers(segment).order_by('pk').values_list('pk', flat=True)[:MAX_MEMBERS + 1])
    if len(ids) > MAX_MEMBERS:
        raise ApprovalConflict('Segment exceeds the 10,000-member planning cap.')
    return ids, segment.rules


class SegmentCapabilities(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = MODULE

    def get(self, request):
        enabled = bool(getattr(settings, POLICY, False))
        return Response({'enabled': enabled, 'stage': _stage(request.user, MODULE) if enabled else None})


class SegmentApprovalView(CategoryApprovalView):
    crm_page_permission = MODULE
    policy_setting = POLICY
    actions = (CREATE,)
    submit_serializer = Submit
    label = 'segment'

    def prepare_payload(self, action, submitted, org_id):
        serializer = Details(data=submitted)
        serializer.is_valid(raise_exception=True)
        details = dict(serializer.validated_data)
        if Segment.objects.filter(organization_id=org_id, name__iexact=details['name']).exists():
            raise ApprovalConflict('A segment already uses this name.')
        ids, rules = membership(org_id, details)
        return {'details': details, 'rules': rules, 'member_count': len(ids), 'membership_digest': digest(ids)}

    def check_duplicate(self, candidates, action, payload):
        if candidates.filter(payload__details__name__iexact=payload['details']['name']).exists():
            raise ApprovalConflict('A pending proposal already uses this segment name.')

    def validate_execution(self, row, org_id):
        if self.prepare_payload(row.action, row.payload['details'], org_id) != row.payload:
            raise ApprovalConflict('Segment membership changed. Submit a new proposal.')
        ids, rules = membership(org_id, row.payload['details'])
        if digest(ids) != row.payload['membership_digest'] or rules != row.payload['rules']:
            raise ApprovalConflict('Segment membership changed. Submit a new proposal.')
        return ids

    def apply_operation(self, row, org, actor, validated):
        details = row.payload['details']
        try:
            with transaction.atomic():
                segment = Segment.objects.create(organization=org, created_by=row.maker,
                    name=details['name'], description=details['description'], is_active=details['is_active'],
                    segment_type=Segment.SegmentType.DYNAMIC, rules=row.payload['rules'])
                segment.customers.set(validated)
        except IntegrityError as exc:
            raise ApprovalConflict('Segment creation conflicts with existing data.') from exc
        create_audit_log(org, actor, 'CREATE', 'Segment', segment.pk, f'Created through approval request #{row.pk}.')
        return segment.pk


class SegmentDecisionView(ApprovalDecisionMixin, SegmentApprovalView):
    pass
