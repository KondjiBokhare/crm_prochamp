"""Campaign planning approvals. Never dispatch messages or incur provider spend."""
import hashlib
import json
from django.conf import settings
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.permissions import HasCRMPagePermission
from .business_approvals import ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalView, StrictSerializer, _stage
from .models import Campaign, Segment, CampaignResponse
from .services import create_audit_log

POLICY='CAMPAIGN_APPROVAL_REQUIRED'
MODULE='campaigns'
CREATE='CREATE_CAMPAIGN'
EDIT='EDIT_CAMPAIGN'
SCHEDULE='SCHEDULE_CAMPAIGN'
PAUSE='UNSCHEDULE_CAMPAIGN'
CANCEL='CANCEL_CAMPAIGN'
ACTIONS=(CREATE,EDIT,SCHEDULE,PAUSE,CANCEL)
MAX_AUDIENCE=10000


def enabled():
    return bool(getattr(settings,POLICY,False))


def require_workflow():
    if enabled():
        raise ApprovalConflict('Campaign writes require independent approval. Delivery and response ingestion are not enabled.')


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()


def audience(org_id,segment_id,lock=False):
    qs=Segment.objects.filter(pk=segment_id,organization_id=org_id,is_active=True)
    if lock:qs=qs.select_for_update()
    segment=qs.first()
    if not segment:raise ApprovalConflict('Choose an active segment belonging to your organization.')
    if segment.customers.exclude(organization_id=org_id).exists():raise ApprovalConflict('Audience contains cross-organization records.')
    ids=list(segment.customers.filter(is_active=True).order_by('pk').values_list('pk',flat=True)[:MAX_AUDIENCE+1])
    if len(ids)>MAX_AUDIENCE:raise ApprovalConflict('Audience exceeds the planning cap of 10,000 customers.')
    return {'segment_id':segment.pk,'segment_name':segment.name,'segment_version':segment.updated_at.isoformat(),'segment_type':segment.segment_type,'rules_digest':digest(segment.rules),'member_count':len(ids),'membership_digest':digest(ids)}


class Details(StrictSerializer):
    name=serializers.CharField(max_length=150)
    description=serializers.CharField(max_length=1000,allow_blank=True,default='')
    campaign_type=serializers.ChoiceField(choices=Campaign.CampaignType.values)
    segment_id=serializers.IntegerField(min_value=1,max_value=2**63-1)
    subject=serializers.CharField(max_length=200)
    message=serializers.CharField(max_length=10000)


class Target(StrictSerializer):
    campaign_id=serializers.IntegerField(min_value=1,max_value=2**63-1)
    expected_fingerprint=serializers.RegexField(r'\A[0-9a-f]{64}\Z')


class EditTarget(Target):
    details=Details()


class ScheduleTarget(Target):
    scheduled_at=serializers.DateTimeField()


class Submit(StrictSerializer):
    action=serializers.ChoiceField(choices=ACTIONS)
    payload=serializers.DictField()
    reason=serializers.CharField(min_length=10,max_length=500)
    def validate(self,attrs):
        cls={CREATE:Details,EDIT:EditTarget,SCHEDULE:ScheduleTarget,PAUSE:Target,CANCEL:Target}[attrs['action']]
        serializer=cls(data=attrs['payload']);serializer.is_valid(raise_exception=True)
        attrs['payload']=dict(serializer.validated_data)
        if attrs['action']==SCHEDULE:attrs['payload']['scheduled_at']=attrs['payload']['scheduled_at'].isoformat()
        return attrs


def snapshot(org_id,pk,lock=False):
    qs=Campaign.objects.filter(pk=pk,organization_id=org_id,segment__organization_id=org_id)
    if lock:qs=qs.select_for_update()
    row=qs.first()
    if not row:raise ApprovalConflict('Campaign not available.')
    ev={k:getattr(row,k) for k in ('name','description','campaign_type','segment_id','subject','message','status')}
    ev.update(campaign_id=row.pk,updated_at=row.updated_at.isoformat(),scheduled_at=row.scheduled_at.isoformat() if row.scheduled_at else None)
    # Existing RUNNING/COMPLETED or response-bearing records are historical and read-only.
    ev['allowed_actions']=[]
    if not row.started_at and not row.completed_at and not CampaignResponse.objects.filter(campaign=row).exists():
        if row.status=='DRAFT':ev['allowed_actions']=[EDIT,SCHEDULE,CANCEL]
        elif row.status=='SCHEDULED':ev['allowed_actions']=[PAUSE,CANCEL]
    ev['fingerprint']=digest(ev)
    return row,ev


def validate_details(org_id,details,exclude=None):
    serializer=Details(data=details);serializer.is_valid(raise_exception=True);data=dict(serializer.validated_data)
    names=Campaign.objects.filter(organization_id=org_id,name__iexact=data['name'])
    if exclude:names=names.exclude(pk=exclude)
    if names.exists():raise ApprovalConflict('Campaign name already exists.')
    return data,audience(org_id,data['segment_id'],lock=True)


def schedule_time(value):
    dt=serializers.DateTimeField().run_validation(value)
    if dt<=timezone.now():raise ApprovalConflict('Schedule must still be in the future.')
    return dt


class Capabilities(APIView):
    permission_classes=[HasCRMPagePermission];crm_page_permission=MODULE
    def get(self,request):return Response({'enabled':enabled(),'stage':_stage(request.user,MODULE) if enabled() else None,'delivery_enabled':False})


class Targets(Capabilities):
    def get(self,request):
        if not enabled():raise NotFound()
        if _stage(request.user,MODULE)!='MAKER':raise PermissionDenied()
        org=request.user.organization_id;rows=Campaign.objects.filter(organization_id=org,segment__organization_id=org,status__in=['DRAFT','SCHEDULED']).order_by('-updated_at','-pk')
        search=request.query_params.get('search','').strip()[:100]
        if search:rows=rows.filter(name__icontains=search)
        pager=PageNumberPagination();pager.page_size=25;result=[]
        for row in pager.paginate_queryset(rows,request,view=self):
            try:ev=snapshot(org,row.pk)[1]
            except ApprovalConflict:continue
            if ev['allowed_actions']:result.append(ev)
        return pager.get_paginated_response(result)


class Segments(Capabilities):
    def get(self,request):
        if not enabled():raise NotFound()
        if _stage(request.user,MODULE)!='MAKER':raise PermissionDenied()
        rows=Segment.objects.filter(organization_id=request.user.organization_id,is_active=True).order_by('name','pk')
        search=request.query_params.get('search','').strip()[:100]
        if search:rows=rows.filter(name__icontains=search)
        pager=PageNumberPagination();pager.page_size=25
        return pager.get_paginated_response([{'id':s.pk,'name':s.name} for s in pager.paginate_queryset(rows,request,view=self)])


class CampaignApprovalView(CategoryApprovalView):
    crm_page_permission=MODULE;policy_setting=POLICY;actions=ACTIONS;submit_serializer=Submit;label='campaign'
    def prepare_payload(self,action,submitted,org_id):
        if action==CREATE:
            data,proof=validate_details(org_id,submitted)
            return {'details':data,'audience':proof,'external_spend_paise':0,'delivery_enabled':False}
        row,ev=snapshot(org_id,submitted['campaign_id'],lock=True)
        if ev['fingerprint']!=submitted['expected_fingerprint'] or action not in ev['allowed_actions']:raise ApprovalConflict('Campaign changed or operation unavailable.')
        result={'campaign_id':row.pk,'evidence':ev,'external_spend_paise':0,'delivery_enabled':False}
        if action==EDIT:
            result['details'],result['audience']=validate_details(org_id,submitted['details'],row.pk)
        if action==SCHEDULE:
            result['scheduled_at']=schedule_time(submitted['scheduled_at']).isoformat()
            result['audience']=audience(org_id,row.segment_id,lock=True)
            if not result['audience']['member_count']:raise ApprovalConflict('Cannot schedule an empty audience.')
        return result
    def check_duplicate(self,candidates,action,payload):
        if payload.get('campaign_id') and candidates.filter(payload__campaign_id=payload['campaign_id']).exists():raise ApprovalConflict('A live campaign proposal already exists.')
        if 'details' in payload and candidates.filter(payload__details__name__iexact=payload['details']['name']).exists():raise ApprovalConflict('A live proposal already uses this campaign name.')
    def validate_execution(self,row,org_id):
        p=row.payload
        if row.action==CREATE:submitted=p['details']
        else:
            submitted={'campaign_id':p['campaign_id'],'expected_fingerprint':p['evidence']['fingerprint']}
            if row.action==EDIT:submitted['details']=p['details']
            if row.action==SCHEDULE:submitted['scheduled_at']=p['scheduled_at']
        if self.prepare_payload(row.action,submitted,org_id)!=p:raise ApprovalConflict('Campaign or audience evidence changed; submit a new proposal.')
        return None if row.action==CREATE else Campaign.objects.select_for_update().get(pk=p['campaign_id'],organization_id=org_id)
    def apply_operation(self,row,org,actor,validated):
        p=row.payload
        if row.action==CREATE:
            campaign=Campaign.objects.create(organization=org,created_by=row.maker,status='DRAFT',**p['details'])
        else:
            campaign=validated
            if row.action==EDIT:
                for k,v in p['details'].items():setattr(campaign,k,v)
                campaign.scheduled_at=None
            elif row.action==SCHEDULE:campaign.status='SCHEDULED';campaign.scheduled_at=schedule_time(p['scheduled_at'])
            elif row.action==PAUSE:campaign.status='DRAFT';campaign.scheduled_at=None
            elif row.action==CANCEL:campaign.status='CANCELLED';campaign.scheduled_at=None
            campaign.save()
        create_audit_log(org,actor,'CREATE' if row.action==CREATE else 'UPDATE','Campaign',campaign.pk,f'{row.action} via approval #{row.pk}; planning only, no send or spend.')
        return campaign.pk


class CampaignDecisionView(ApprovalDecisionMixin,CampaignApprovalView):pass
