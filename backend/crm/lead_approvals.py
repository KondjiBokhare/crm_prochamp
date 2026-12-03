"""Tenant-scoped lead proposals with independent execution and immutable evidence."""
from decimal import Decimal
import uuid

from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from accounts.models import User
from accounts.approval_authorities import ORDINARY_ROLES
from .business_approvals import (ApprovalConflict, ApprovalDecisionMixin,
    CategoryApprovalCapabilitiesView, CategoryApprovalView, StrictSerializer, _stage)
from .campaign_approvals import digest
from .models import Customer, Lead
from .services import create_audit_log

MODULE = 'leads'
POLICY = 'LEAD_APPROVAL_REQUIRED'
CREATE, EDIT, ASSIGN, FOLLOWUP, CONVERT = ('CREATE_LEAD', 'UPDATE_LEAD', 'ASSIGN_LEAD', 'LOG_FOLLOWUP', 'CONVERT_LEAD')
ACTIONS = (CREATE, EDIT, ASSIGN, FOLLOWUP, CONVERT)
EDITABLE = tuple(v for v in Lead.LeadStatus.values if v != Lead.LeadStatus.CONVERTED)


def require_workflow():
    if getattr(settings, POLICY, False):
        raise ApprovalConflict('Lead changes require independent approval. Use the lead approval workspace.')


class Details(StrictSerializer):
    name = serializers.CharField(max_length=120)
    email = serializers.EmailField(max_length=180)
    phone = serializers.CharField(max_length=32, allow_blank=True, default='')
    company = serializers.CharField(max_length=120, allow_blank=True, default='Independent')
    city = serializers.CharField(max_length=80, allow_blank=True, default='')
    source = serializers.ChoiceField(choices=Lead.LeadSource.values, default=Lead.LeadSource.WEBSITE)
    status = serializers.ChoiceField(choices=EDITABLE, default=Lead.LeadStatus.NEW)
    score = serializers.IntegerField(min_value=0, max_value=100, default=50)
    estimated_value = serializers.DecimalField(max_digits=12, decimal_places=2, min_value=Decimal('0'), default=Decimal('0'))
    next_follow_up_at = serializers.DateField(allow_null=True, default=None)
    notes = serializers.CharField(max_length=2000, allow_blank=True, default='')


class Target(StrictSerializer):
    lead_id = serializers.IntegerField(min_value=1)
    fingerprint = serializers.RegexField(r'^[a-f0-9]{64}$')


class Edit(Target):
    details = Details()


class Assignment(Target):
    staff_id = serializers.IntegerField(min_value=1, allow_null=True)


class Followup(Target):
    type = serializers.ChoiceField(choices=('Call', 'Email', 'Meeting', 'Note'))
    summary = serializers.CharField(max_length=1000)
    next_follow_up_at = serializers.DateField(allow_null=True, default=None)


def canonical(data):
    return {key: canonical(value) if isinstance(value, dict) else
            str(value) if isinstance(value, Decimal) else value.isoformat() if hasattr(value, 'isoformat') else value
            for key, value in data.items()}


class Submit(StrictSerializer):
    action = serializers.ChoiceField(choices=ACTIONS)
    payload = serializers.DictField()
    reason = serializers.CharField(min_length=10, max_length=500)

    def validate(self, attrs):
        cls = {CREATE: Details, EDIT: Edit, ASSIGN: Assignment, FOLLOWUP: Followup, CONVERT: Target}[attrs['action']]
        validator = cls(data=attrs['payload'])
        validator.is_valid(raise_exception=True)
        attrs['payload'] = canonical(dict(validator.validated_data))
        return attrs


def details_for(lead):
    return canonical({key: getattr(lead, key) for key in Details().fields})


def snapshot(lead):
    details = details_for(lead)
    evidence = {'lead_id': lead.pk, 'code': lead.lead_code, 'details': details,
                'assigned_to': lead.assigned_to, 'updated_at': lead.updated_at.isoformat(),
                'converted_customer_id': lead.converted_customer_id,
                'history_digest': digest([lead.follow_ups, lead.status_history])}
    evidence['fingerprint'] = digest(evidence)
    return evidence


def valid_details(org_id, details, lead=None):
    serializer = Details(data=details)
    serializer.is_valid(raise_exception=True)
    clean = dict(serializer.validated_data)
    clean['name'] = ' '.join(clean['name'].split())
    clean['email'] = clean['email'].strip().lower()
    duplicate = Lead.objects.filter(organization_id=org_id, email__iexact=clean['email']).exclude(status__in=['Converted', 'Lost'])
    if lead:
        duplicate = duplicate.exclude(pk=lead.pk)
    if duplicate.exists():
        raise ApprovalConflict('An open lead already exists for this email.')
    return canonical(clean)


def staff_query(org_id):
    return User.objects.filter(organization_id=org_id, is_active=True, is_staff=False, is_superuser=False,
        security_locked_at__isnull=True, security_recovery_approver=False, role__in=ORDINARY_ROLES)


def assignment_evidence(org_id, staff_id):
    if staff_id is None:
        return {'staff_id': None, 'email': 'Unassigned'}
    staff = staff_query(org_id).select_for_update().filter(pk=staff_id).first()
    if not staff or not isinstance(staff.crm_permissions, list) or MODULE not in staff.crm_permissions:
        raise ApprovalConflict('Choose an active staff member with lead page access.')
    return {'staff_id': staff.pk, 'email': staff.email}


def conversion_evidence(org_id, lead):
    if lead.status not in ['Qualified', 'Proposal'] or lead.converted_customer_id:
        raise ApprovalConflict('Only qualified or proposal-stage leads may be converted.')
    matches = list(Customer.objects.select_for_update().filter(organization_id=org_id, email__iexact=lead.email).order_by('pk')[:2])
    if len(matches) > 1:
        raise ApprovalConflict('Multiple customers match this email. Resolve the duplicate first.')
    if matches and not matches[0].is_active:
        raise ApprovalConflict('The matching customer is inactive.')
    return {'customer_id': matches[0].pk, 'updated_at': matches[0].updated_at.isoformat()} if matches else {'customer_id': None}


class LeadCapabilities(CategoryApprovalCapabilitiesView):
    crm_page_permission = MODULE
    policy_setting = POLICY


class LeadTargets(LeadCapabilities):
    def get(self, request):
        if not getattr(settings, POLICY, False):
            raise NotFound()
        if _stage(request.user, MODULE) != 'MAKER':
            raise PermissionDenied()
        org_id = request.user.organization_id
        rows = Lead.objects.filter(organization_id=org_id, converted_customer_id__isnull=True).exclude(status='Converted').order_by('-updated_at', '-pk')
        search = request.query_params.get('search', '').strip()[:120]
        if search:
            rows = rows.filter(Q(lead_code__icontains=search) | Q(name__icontains=search) | Q(email__icontains=search))
        pager = PageNumberPagination(); pager.page_size = 25
        return pager.get_paginated_response([snapshot(row) for row in pager.paginate_queryset(rows, request, view=self)])


class LeadStaff(LeadCapabilities):
    def get(self, request):
        if not getattr(settings, POLICY, False):
            raise NotFound()
        if _stage(request.user, MODULE) != 'MAKER':
            raise PermissionDenied()
        rows = staff_query(request.user.organization_id).order_by('email')
        # JSON containment is supported by the PostgreSQL approval environment.
        rows = rows.filter(crm_permissions__contains=[MODULE])
        pager = PageNumberPagination(); pager.page_size = 100
        return pager.get_paginated_response([{'id': u.pk, 'email': u.email} for u in pager.paginate_queryset(rows, request, view=self)])


class LeadApprovalView(CategoryApprovalView):
    crm_page_permission = MODULE
    policy_setting = POLICY
    actions = ACTIONS
    submit_serializer = Submit
    label = 'lead'

    def prepare_payload(self, action, submitted, org_id):
        if action == CREATE:
            details = valid_details(org_id, submitted)
            if details['status'] != 'New':
                raise serializers.ValidationError('New lead proposals must start at New.')
            return {'details': details}
        lead = Lead.objects.select_for_update().filter(organization_id=org_id, pk=submitted['lead_id']).first()
        if not lead or lead.status == 'Converted' or lead.converted_customer_id:
            raise ApprovalConflict('Lead is not eligible for this operation.')
        before = snapshot(lead)
        if before['fingerprint'] != submitted['fingerprint']:
            raise ApprovalConflict('Lead changed. Refresh and submit a new proposal.')
        result = {'lead_id': lead.pk, 'before': before, 'submitted': submitted}
        if action == EDIT:
            result['details'] = valid_details(org_id, submitted['details'], lead)
            if result['details'] == before['details']:
                raise serializers.ValidationError('Change at least one lead field.')
        elif action == ASSIGN:
            result['assignment'] = assignment_evidence(org_id, submitted['staff_id'])
            if result['assignment']['email'] == lead.assigned_to:
                raise serializers.ValidationError('Choose a different owner.')
        elif action == FOLLOWUP:
            if lead.status == 'Lost':
                raise ApprovalConflict('Reopen a lost lead before logging follow-ups.')
            if len(lead.follow_ups or []) >= 1000:
                raise ApprovalConflict('Lead follow-up history has reached its capacity.')
        elif action == CONVERT:
            result['conversion'] = conversion_evidence(org_id, lead)
        return result

    def check_duplicate(self, candidates, action, payload):
        if action == CREATE:
            matches = candidates.filter(action=CREATE, payload__details__email__iexact=payload['details']['email'])
        else:
            matches = candidates.filter(payload__lead_id=payload['lead_id'])
        if matches.exists():
            raise ApprovalConflict('A pending proposal already exists for this lead.')

    def validate_execution(self, row, org_id):
        submitted = row.payload['details'] if row.action == CREATE else row.payload['submitted']
        if self.prepare_payload(row.action, submitted, org_id) != row.payload:
            raise ApprovalConflict('Lead or related records changed. Submit a new proposal.')
        return row.payload

    def apply_operation(self, row, org, actor, validated):
        now = timezone.now()
        history = lambda status, **extra: {'status': status, 'at': now.isoformat(), 'by': actor.email, **extra}
        if row.action == CREATE:
            lead = Lead.objects.create(organization=org, created_by=row.maker, **validated['details'],
                status_history=[history('New')])
        else:
            lead = Lead.objects.select_for_update().get(organization=org, pk=validated['lead_id'])
            old_status = lead.status
            events = list(lead.status_history or [])
            if row.action == EDIT:
                for key, value in validated['details'].items():
                    setattr(lead, key, value)
            elif row.action == ASSIGN:
                previous = lead.assigned_to
                lead.assigned_to = validated['assignment']['email']
                events.append(history(lead.status, event='Assignment', **{'from': previous, 'to': lead.assigned_to}))
            elif row.action == FOLLOWUP:
                data = validated['submitted']
                lead.follow_ups = list(lead.follow_ups or []) + [{'id': f'LFU-{uuid.uuid4().hex[:10].upper()}',
                    'type': data['type'], 'summary': data['summary'], 'at': now.isoformat(),
                    'nextFollowUpAt': data['next_follow_up_at'] or '', 'by': row.maker.email}]
                lead.next_follow_up_at = data['next_follow_up_at']
                if lead.status == 'New' and data['type'] != 'Note':
                    lead.status = 'Contacted'
            elif row.action == CONVERT:
                customer_id = validated['conversion']['customer_id']
                if customer_id:
                    customer = Customer.objects.get(organization=org, pk=customer_id)
                else:
                    parts = lead.name.split()
                    customer = Customer.objects.create(organization=org, first_name=parts[0][:100],
                        last_name=' '.join(parts[1:])[:100], email=lead.email.lower(), phone=lead.phone[:20],
                        lifecycle_stage=Customer.LifecycleStage.CUSTOMER)
                lead.converted_customer = customer
                lead.converted_at = now
                lead.status = 'Converted'
            if lead.status != old_status:
                events.append(history(lead.status))
            lead.status_history = events
            lead.save()
        create_audit_log(org, actor, 'CREATE' if row.action == CREATE else 'UPDATE', 'Lead', lead.pk,
                         f'{row.action} applied through approval request #{row.pk}.')
        return lead.pk


class LeadDecisionView(ApprovalDecisionMixin, LeadApprovalView):
    pass
