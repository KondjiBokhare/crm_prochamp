"""Tenant-scoped service-desk decisions, never financial or inventory mutations."""
import hashlib
import json
from datetime import timedelta
from django.conf import settings
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, Throttled
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.models import User, Organization
from accounts.permissions import HasCRMPagePermission
from .business_approvals import (ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalView,
    StrictSerializer, _stage, _live_actor, _users)
from .models import (SupportTicket as Ticket, SupportTicketMessage as Message, Order,
    OrderReturnRequest, RazorpayRefund, SecureReplacement, Notification, BusinessApprovalRequest as Approval)
from .services import create_audit_log

POLICY = 'SUPPORT_APPROVAL_REQUIRED'
STATUS, PRIORITY, ASSIGN = 'CHANGE_TICKET_STATUS', 'CHANGE_TICKET_PRIORITY', 'ASSIGN_TICKET'
ACTIONS = (STATUS, PRIORITY, ASSIGN)
TRANSITIONS = {'Open': ('In Progress','Waiting on Customer','Resolved'),
    'In Progress': ('Open','Waiting on Customer','Resolved'),
    'Waiting on Customer': ('Open','In Progress','Resolved'), 'Resolved': ('Open','Closed'), 'Closed': ('Open',)}


def enabled():
    return bool(getattr(settings, POLICY, False))


def block_legacy_write():
    if enabled():
        raise ApprovalConflict('Use the authorized support workflow; direct ticket changes are disabled.')


def lock_customer_intake(org, user):
    Organization.objects.select_for_update().get(pk=org.pk)
    if Ticket.objects.filter(organization=org, created_by=user, created_at__gte=timezone.now()-timedelta(hours=1)).count() >= 10:
        raise Throttled(wait=3600, detail='Maximum 10 new tickets per rolling hour.')


def owned_order(org_id, customer_id, order_code, source_user_id=None):
    if not order_code:
        return None
    qs = Order.objects.filter(organization_id=org_id, customer_id=customer_id, order_number=order_code)
    if source_user_id is not None:
        qs = qs.filter(source_user_id=source_user_id)
    order = qs.first() if customer_id else None
    if not order:
        raise ApprovalConflict('The linked order is not owned by this ticket customer.')
    return order


def message_limit(org_id, user_id):
    if Message.objects.filter(ticket__organization_id=org_id, author_id=user_id,
            created_at__gte=timezone.now()-timedelta(hours=1)).count() >= 25:
        raise Throttled(wait=3600, detail='Maximum 25 support messages per rolling hour.')


def assignees(org_id):
    users = User.objects.filter(organization_id=org_id, is_active=True, is_staff=False, is_superuser=False,
        security_locked_at__isnull=True, security_recovery_approver=False).order_by('pk')
    return [u for u in users if _stage(u, 'support') == 'MAKER' and 0 < len(u.email) <= 120]


def assignment_matches(ticket, user):
    # Text assignment is a display label, not an authorization credential.
    row = Approval.objects.filter(organization_id=ticket.organization_id,module='support',action=ASSIGN,
        status=Approval.Status.APPLIED,result_id=ticket.pk,payload__ticket_id=ticket.pk).order_by('-decided_at','-pk').first()
    return bool(row and row.payload.get('change') == {'assignee_id':user.pk,'assigned_to':user.email}
        and ticket.assigned_to == user.email)


def snapshot(org_id, ticket_id, lock=False):
    qs = Ticket.objects.filter(organization_id=org_id, pk=ticket_id)
    if lock:
        qs = qs.select_for_update()
    ticket = qs.first()
    if not ticket:
        raise ApprovalConflict('Ticket is not available in this organization.')
    order = owned_order(org_id, ticket.customer_id, ticket.order_id)
    linked = None
    if order:
        linked = {'order_number':order.order_number,'status':order.status,
            'refunds':list(RazorpayRefund.objects.filter(attempt__allocation__organization_id=org_id,
                attempt__allocation__order=order).order_by('pk').values('id','state','amount')),
            'returns':list(OrderReturnRequest.objects.filter(organization_id=org_id,order=order).order_by('pk').values('id','status')),
            'replacements':list(SecureReplacement.objects.filter(item__return_request__organization_id=org_id,
                item__return_request__order=order,order__organization_id=org_id).order_by('pk').values('order__order_number','order__status'))}
    # Hash message content too, even when an unexpected write omitted updated_at.
    thread = list(ticket.messages.order_by('pk').values_list('pk','text','is_internal','author_id'))
    evidence = {'ticket_id':ticket.pk,'ticket_code':ticket.ticket_code,'subject':ticket.subject,
        'status':ticket.status,'priority':ticket.priority,'assigned_to':ticket.assigned_to,
        'category':ticket.category,'description':ticket.description,'order_id':ticket.order_id,
        'linked_order':linked,'updated_at':ticket.updated_at.isoformat(), 'customer_id':ticket.customer_id,
        'thread_fingerprint':hashlib.sha256(json.dumps(thread,ensure_ascii=True).encode()).hexdigest()}
    evidence['fingerprint'] = hashlib.sha256(json.dumps(evidence,sort_keys=True,ensure_ascii=True).encode()).hexdigest()
    return ticket, evidence


class Capabilities(APIView):
    permission_classes = [HasCRMPagePermission]
    crm_page_permission = 'support'
    def get(self, request):
        return Response({'enabled':enabled(),'stage':_stage(request.user,'support') if enabled() else None})


class Targets(Capabilities):
    def get(self, request):
        if not enabled(): raise NotFound()
        if _stage(request.user,'support') != 'MAKER': raise PermissionDenied()
        org = request.user.organization_id
        rows = Ticket.objects.filter(organization_id=org).order_by('-updated_at','-pk')
        search = request.query_params.get('search','').strip()[:100]
        if search: rows = rows.filter(Q(ticket_code__icontains=search)|Q(subject__icontains=search))
        pager = PageNumberPagination(); pager.page_size = 25
        result=[]
        for ticket in pager.paginate_queryset(rows,request,view=self):
            try: result.append(snapshot(org,ticket.pk)[1])
            except ApprovalConflict: continue
        response=pager.get_paginated_response(result)
        response.data['assignees']=[{'id':u.pk,'email':u.email} for u in assignees(org)]
        return response


class Payload(StrictSerializer):
    ticket_id = serializers.IntegerField(min_value=1,max_value=2**63-1)
    expected_fingerprint = serializers.RegexField(r'\A[0-9a-f]{64}\Z')
    status = serializers.ChoiceField(choices=Ticket.TicketStatus.values,required=False)
    priority = serializers.ChoiceField(choices=Ticket.TicketPriority.values,required=False)
    assignee_id = serializers.IntegerField(min_value=1,max_value=2**63-1,allow_null=True,required=False)
    resolution = serializers.CharField(min_length=10,max_length=1000,required=False)


class Submit(StrictSerializer):
    action=serializers.ChoiceField(choices=ACTIONS)
    payload=serializers.DictField()
    reason=serializers.CharField(max_length=500)
    def validate(self, attrs):
        s=Payload(data=attrs['payload']);s.is_valid(raise_exception=True);p=dict(s.validated_data)
        keys={'ticket_id','expected_fingerprint', {STATUS:'status',PRIORITY:'priority',ASSIGN:'assignee_id'}[attrs['action']]}
        if attrs['action']==STATUS and p.get('status') in ('Resolved','Closed'):keys.add('resolution')
        if set(p)!=keys:raise serializers.ValidationError({'payload':'Supply only the fields required for this operation.'})
        attrs['payload']=p;return attrs


def proposed(action,p,ticket,org_id):
    if action==STATUS:
        if p['status'] not in TRANSITIONS.get(ticket.status,()):raise ApprovalConflict('Invalid ticket status transition.')
        return {'status':p['status'], **({'resolution':p['resolution']} if 'resolution' in p else {})}
    if ticket.status=='Closed':raise ApprovalConflict('Reopen the ticket before changing priority or assignment.')
    if action==PRIORITY:
        if p['priority']==ticket.priority:raise ApprovalConflict('Priority is unchanged.')
        return {'priority':p['priority']}
    user=next((u for u in assignees(org_id) if u.pk==p['assignee_id']),None)
    if p['assignee_id'] is not None and user is None:raise ApprovalConflict('Select an active same-tenant support Maker.')
    name=user.email if user else 'Unassigned'
    if name==ticket.assigned_to and (user is None or assignment_matches(ticket,user)):raise ApprovalConflict('Assignee is unchanged.')
    return {'assignee_id':p['assignee_id'],'assigned_to':name}


class SupportApprovalView(CategoryApprovalView):
    crm_page_permission='support';policy_setting=POLICY;actions=ACTIONS;submit_serializer=Submit;label='support'
    def prepare_payload(self,action,submitted,org_id):
        ticket,evidence=snapshot(org_id,submitted['ticket_id'],lock=True)
        if submitted['expected_fingerprint']!=evidence['fingerprint']:raise ApprovalConflict('Ticket changed; refresh evidence.')
        return {'evidence':evidence,'ticket_id':ticket.pk,'change':proposed(action,submitted,ticket,org_id)}
    def check_duplicate(self,candidates,action,payload):
        if candidates.filter(payload__ticket_id=payload['ticket_id']).exists():raise ApprovalConflict('A live proposal already exists for this ticket.')
    def validate_execution(self,row,org_id):
        ticket,evidence=snapshot(org_id,row.payload['ticket_id'],lock=True)
        if evidence!=row.payload['evidence'] or proposed(row.action,row.payload['change'],ticket,org_id)!=row.payload['change']:
            raise ApprovalConflict('Ticket or assignee evidence changed; submit a fresh proposal.')
        return ticket
    def apply_operation(self,row,org,actor,validated):
        ticket=validated; change=row.payload['change'];field={STATUS:'status',PRIORITY:'priority',ASSIGN:'assigned_to'}[row.action]
        before=getattr(ticket,field);after=change[field];setattr(ticket,field,after)
        history=list(ticket.status_history or []);history.append({'id':f'{ticket.ticket_code}-H{len(history)+1}',
            'type':'Approved '+field,'from':before,'to':after,'by':actor.email,'at':timezone.now().isoformat(),'approval_id':row.pk})
        ticket.status_history=history;ticket.save(update_fields=[field,'status_history','updated_at'])
        if row.action==STATUS and 'resolution' in change:
            Message.objects.create(ticket=ticket,author=actor,author_name='TechGear Support',text=change['resolution'],is_internal=False)
        if row.action==STATUS:
            Notification.objects.create(organization=org,title='Support ticket update',message=f'Ticket {ticket.ticket_code}: {after}.',
                notification_type='support',audience='customer',recipient_email=ticket.customer_email,source='support-approval',link='/support',metadata={'ticketId':ticket.ticket_code},created_by=actor)
        create_audit_log(org,actor,'UPDATE','SupportTicket',ticket.pk,f'Approved {field} update via approval #{row.pk}.')
        return ticket.pk


class SupportDecisionView(ApprovalDecisionMixin, SupportApprovalView):
    pass
