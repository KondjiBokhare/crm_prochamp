"""Tenant-scoped communication proposals; publication only at final approval."""
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from . import communication_validation as v
from .business_approvals import (ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalView,
                                CategoryApprovalCapabilitiesView, StrictSerializer)
from .campaign_approvals import digest
from .models import CommunicationLog, CommunicationTemplate, Customer, Notification, Segment
from .services import create_audit_log

MODULE = 'communications'
ACTION = 'PUBLISH_COMMUNICATION'
POLICY = 'COMMUNICATION_APPROVAL_REQUIRED'
# Deliberate bounded fanout per proposal; independent of the HTTP action quota.
MAX_RECIPIENTS = 1000


class Submit(StrictSerializer):
    action = serializers.ChoiceField(choices=(ACTION,))
    payload = serializers.DictField()
    reason = serializers.CharField(min_length=10, max_length=500)

    def validate_payload(self, value):
        return canonical_details(value)

    def validate_reason(self, value):
        return v.plain_text(value, 'reason', 10, 500, True)


class Decision(StrictSerializer):
    decision = serializers.ChoiceField(choices=('verify', 'approve', 'reject'))
    note = serializers.CharField(min_length=10, max_length=500)

    def validate_note(self, value):
        return v.plain_text(value, 'note', 10, 500, True)


def canonical_details(data):
    v.require_fields(data, v.DISPATCH_FIELDS)
    channel = v.choice(data.get('channel'), 'channel', v.CHANNELS)
    subject = v.plain_text(data.get('subject'), 'subject', 1, 160)
    body = v.plain_text(data.get('body'), 'body', 5, 2000 if channel == 'In-app' else 3000, True)
    notification_type = v.choice(data.get('type', 'general'), 'type', v.TYPES)
    link = v.choice(data.get('link', ''), 'link', v.LINKS)
    segment_id = v.audience_id(data.get('audience'))
    raw = data.get('scheduledAt', '')
    if not isinstance(raw, str) or len(raw) > 40:
        raise ValidationError({'scheduledAt': 'Choose a valid date and time.'})
    scheduled = None
    if raw:
        try:
            scheduled = parse_datetime(raw)
        except (ValueError, OverflowError):
            pass
        if scheduled is None or timezone.is_naive(scheduled) or scheduled <= timezone.now():
            raise ValidationError({'scheduledAt': 'Choose a future date and time with timezone.'})
    template_id = None
    if data.get('templateId') not in (None, ''):
        template_id = v.positive_id(data['templateId'], 'templateId')
    return {'channel':channel, 'subject':subject, 'body':body,
        'audience':f'segment:{segment_id}' if segment_id is not None else 'all',
        'scheduledAt':scheduled.isoformat() if scheduled else '', 'templateId':template_id,
        'type':notification_type, 'link':link}


def snapshot(data, org_id):
    details = canonical_details(data)
    segment_id = v.audience_id(details['audience'])
    label = 'All customers'
    customers = Customer.objects.filter(organization_id=org_id, is_active=True)
    if segment_id is not None:
        segment = get_object_or_404(Segment.objects.select_for_update(), organization_id=org_id, pk=segment_id, is_active=True)
        label = segment.name
        customers = segment.customers.filter(organization_id=org_id, is_active=True)
    if details['templateId'] is not None:
        get_object_or_404(CommunicationTemplate.objects.select_for_update(), organization_id=org_id,
            pk=details['templateId'], channel=details['channel'], status__in=('Active', 'Draft'))
    # Read exact customer IDs and addresses once, then reuse that same list when
    # applying. Lock the selected customer rows; never expand audience at publish.
    members = list(customers.select_for_update().order_by('pk').values_list('pk', 'email')[:MAX_RECIPIENTS + 1])
    if len(members) > MAX_RECIPIENTS:
        raise ApprovalConflict(f'Audience exceeds {MAX_RECIPIENTS} customer records. Select a smaller segment.')
    addresses = sorted({email.strip().lower() for _, email in members if email and email.strip()})
    if not addresses:
        raise ApprovalConflict('No active customer recipients in this audience.')
    return {'details':details, 'audience_label':label, 'recipient_count':len(addresses),
            'membership_digest':digest([[pk, email.strip().lower() if email else ''] for pk, email in members])}, addresses


class CommunicationCapabilities(CategoryApprovalCapabilitiesView):
    crm_page_permission = MODULE
    policy_setting = POLICY


class CommunicationApproval(CategoryApprovalView):
    crm_page_permission = MODULE
    policy_setting = POLICY
    actions = (ACTION,)
    submit_serializer = Submit
    label = 'communication'

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if request.method == 'POST' and not request.headers.get('Idempotency-Key'):
            raise ValidationError('A request identity is required.')

    def prepare_payload(self, action, submitted, org_id):
        return snapshot(submitted, org_id)[0]

    def check_duplicate(self, candidates, action, payload):
        # Prevent an identical live message/audience proposal even with a new key.
        if candidates.filter(action=action, payload__details=payload['details']).exists():
            raise ApprovalConflict('An identical communication proposal is already pending.')

    def validate_execution(self, row, org_id):
        current, addresses = snapshot(row.payload['details'], org_id)
        if current != row.payload:
            raise ApprovalConflict('Audience or communication evidence changed. Submit a new proposal.')
        return addresses

    def apply_operation(self, row, org, actor, validated):
        d = row.payload['details']
        scheduled = parse_datetime(d['scheduledAt']) if d['scheduledAt'] else None
        status = 'Scheduled' if scheduled else 'Sent' if d['channel'] == 'In-app' else 'Recorded (not sent)'
        entry = CommunicationLog.objects.create(organization=org, subject=d['subject'], body=d['body'],
            channel=d['channel'], audience=row.payload['audience_label'], audience_key=d['audience'],
            recipient_count=len(validated), notification_type=d['type'], status=status,
            scheduled_at=scheduled, sent_at=timezone.now() if status == 'Sent' else None,
            actor=actor.email, template_id=d['templateId'], created_by=row.maker)
        if status == 'Sent':
            Notification.objects.create(organization=org, title=d['subject'], message=d['body'],
                notification_type=d['type'], audience='customer', recipient_emails=validated,
                link=d['link'], source='crm-communication', created_by=actor,
                metadata={'communicationLogId':entry.pk, 'audienceKey':d['audience'], 'approvalId':row.pk})
        create_audit_log(org, actor, 'CREATE', 'CommunicationLog', entry.pk,
                         f'Communication {status} via independent approval #{row.pk}; {len(validated)} recipients.')
        return entry.pk


class CommunicationDecision(ApprovalDecisionMixin, CommunicationApproval):
    decision_serializer = Decision
