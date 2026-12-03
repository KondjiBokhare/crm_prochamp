"""Tenant-scoped approval-only storefront marketing content. No remote fetching."""
import hashlib
import json
import re
from urllib.parse import urlsplit, unquote
from zoneinfo import ZoneInfo
from django.conf import settings
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.permissions import HasCRMPagePermission
from .business_approvals import ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalView, StrictSerializer, _stage
from .models import Banner, HomepagePromotionSettings, Product
from .services import create_audit_log

POLICY='PROMOTION_APPROVAL_REQUIRED'
CREATE='CREATE_BANNER'; EDIT='EDIT_BANNER'; ACTIVATE='ACTIVATE_BANNER'; PAUSE='PAUSE_BANNER'; DELETE='DELETE_BANNER'
UPDATE='UPDATE_HOMEPAGE_PROMOTION'
BANNER_ACTIONS=(CREATE,EDIT,ACTIVATE,PAUSE,DELETE)


def enabled(): return bool(getattr(settings,POLICY,False))


def require_workflow():
    if enabled(): raise ApprovalConflict('Storefront marketing changes require independent approval.')


def digest(value): return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()


def safe_urls(target,image):
    # Restrict navigation to this storefront; reject browser URL parser ambiguities,
    # including encoded slashes/backslashes, whitespace and control characters.
    decoded=unquote(target)
    if not target.startswith('/') or decoded.startswith('//') or '\\' in decoded or any(c.isspace() or ord(c)<32 or ord(c)==127 for c in decoded):
        raise serializers.ValidationError('Banner destination must be a safe same-site path.')
    if '%' in decoded or any(c in decoded for c in '<>'):
        raise serializers.ValidationError('Ambiguous banner destination.')
    if image:
        try: parts=urlsplit(image); host=parts.hostname; port=parts.port
        except ValueError: raise serializers.ValidationError('Invalid image URL.') from None
        if parts.scheme!='https' or not host or parts.username is not None or parts.password is not None or port not in (None,443) or '\\' in image or any(c.isspace() or ord(c)<32 or ord(c)==127 for c in image):
            raise serializers.ValidationError('Image must be an HTTPS URL without credentials.')


class Details(StrictSerializer):
    name=serializers.CharField(max_length=100)
    eyebrow=serializers.CharField(max_length=70,allow_blank=True,default='')
    title=serializers.CharField(max_length=100)
    subtitle=serializers.CharField(max_length=220,allow_blank=True,default='')
    button_text=serializers.CharField(max_length=35,allow_blank=True,default='Shop Now')
    target_url=serializers.CharField(max_length=500,default='/products')
    image_url=serializers.URLField(max_length=1000,allow_blank=True,default='')
    placement=serializers.ChoiceField(choices=Banner.Placement.values)
    background_color=serializers.RegexField(r'\A#[0-9a-fA-F]{6}\Z')
    text_color=serializers.RegexField(r'\A#[0-9a-fA-F]{6}\Z')
    start_date=serializers.DateField()
    end_date=serializers.DateField()
    def validate(self,attrs):
        safe_urls(attrs['target_url'],attrs['image_url'])
        if attrs['end_date']<attrs['start_date']: raise serializers.ValidationError('Invalid banner date range.')
        return attrs


class Target(StrictSerializer):
    banner_id=serializers.IntegerField(min_value=1,max_value=2**63-1)
    expected_fingerprint=serializers.RegexField(r'\A[0-9a-f]{64}\Z')


class EditTarget(Target): details=Details()


class PromotionDetails(StrictSerializer):
    enabled=serializers.BooleanField()
    selection_mode=serializers.ChoiceField(choices=HomepagePromotionSettings.SelectionMode.values)
    featured_product_ids=serializers.ListField(child=serializers.IntegerField(min_value=1,max_value=2**63-1),max_length=2)
    section_title=serializers.CharField(max_length=100)
    subtitle=serializers.CharField(max_length=180,allow_blank=True)
    def validate(self,attrs):
        ids=attrs['featured_product_ids']
        if len(set(ids))!=len(ids) or (attrs['selection_mode']=='AUTO' and ids) or (attrs['enabled'] and attrs['selection_mode']=='MANUAL' and not ids):
            raise serializers.ValidationError('Invalid featured product selection.')
        return attrs


class PromotionTarget(StrictSerializer):
    expected_fingerprint=serializers.RegexField(r'\A[0-9a-f]{64}\Z')
    details=PromotionDetails()


def json_details(data):
    return {k:(v.isoformat() if k in ('start_date','end_date') else v) for k,v in data.items()}


class BannerSubmit(StrictSerializer):
    action=serializers.ChoiceField(choices=BANNER_ACTIONS)
    payload=serializers.DictField()
    reason=serializers.CharField(min_length=10,max_length=500)
    def validate(self,attrs):
        cls={CREATE:Details,EDIT:EditTarget,ACTIVATE:Target,PAUSE:Target,DELETE:Target}[attrs['action']]
        s=cls(data=attrs['payload']);s.is_valid(raise_exception=True);data=dict(s.validated_data)
        if attrs['action']==CREATE: data=json_details(data)
        elif attrs['action']==EDIT: data['details']=json_details(data['details'])
        attrs['payload']=data;return attrs


class PromotionSubmit(StrictSerializer):
    action=serializers.ChoiceField(choices=(UPDATE,))
    payload=PromotionTarget()
    reason=serializers.CharField(min_length=10,max_length=500)


def banner_snapshot(org_id,pk,lock=False):
    qs=Banner.objects.filter(organization_id=org_id,pk=pk)
    if lock:qs=qs.select_for_update()
    row=qs.first()
    if not row:raise ApprovalConflict('Banner not available.')
    ev=json_details({k:getattr(row,k) for k in Details().fields})
    ev.update(banner_id=row.pk,status=row.status,updated_at=row.updated_at.isoformat())
    ev['allowed_actions']={Banner.BannerStatus.DRAFT:[EDIT,ACTIVATE,DELETE],Banner.BannerStatus.PAUSED:[EDIT,ACTIVATE,DELETE],Banner.BannerStatus.ACTIVE:[PAUSE]}.get(row.status,[])
    ev['fingerprint']=digest(ev);return row,ev


def promotion_snapshot(org_id,lock=False):
    qs=HomepagePromotionSettings.objects.filter(organization_id=org_id)
    if lock:qs=qs.select_for_update()
    row=qs.first();source=row or HomepagePromotionSettings()
    ev={k:getattr(source,k) for k in PromotionDetails().fields}
    ev.update(promotion_id=row.pk if row else None,updated_at=row.updated_at.isoformat() if row else None)
    ev['fingerprint']=digest(ev);return row,ev


def banner_details(org_id,data,exclude=None):
    s=Details(data=data);s.is_valid(raise_exception=True);data=json_details(s.validated_data)
    qs=Banner.objects.filter(organization_id=org_id,name__iexact=data['name'])
    if exclude:qs=qs.exclude(pk=exclude)
    if qs.exists():raise ApprovalConflict('Banner name already exists.')
    return data


def promotion_details(org_id,data):
    s=PromotionDetails(data=data);s.is_valid(raise_exception=True);data=dict(s.validated_data)
    ids=data['featured_product_ids'];rows=list(Product.objects.select_for_update().filter(organization_id=org_id,pk__in=ids,status='Active',stock__gt=0,category__organization_id=org_id,category__is_active=True).order_by('pk'))
    if len(rows)!=len(ids):raise ApprovalConflict('Featured products must be active, in stock and tenant-owned.')
    # Bind identity, not fluctuating inventory/price. Revalidate availability at every stage.
    return data,[{'id':p.pk,'sku':p.sku,'name':p.name} for p in rows]


class BannerCapabilities(APIView):
    permission_classes=[HasCRMPagePermission];crm_page_permission='banners'
    def get(self,request):return Response({'enabled':enabled(),'stage':_stage(request.user,self.crm_page_permission) if enabled() else None})


class PromotionCapabilities(BannerCapabilities):crm_page_permission='homepagePromotions'


class BannerTargets(BannerCapabilities):
    def get(self,request):
        if not enabled():raise NotFound()
        org=request.user.organization_id;qs=Banner.objects.filter(organization_id=org).order_by('-updated_at','-pk')
        pager=PageNumberPagination();pager.page_size=25
        return pager.get_paginated_response([banner_snapshot(org,row.pk)[1] for row in pager.paginate_queryset(qs,request,view=self)])


class PromotionTargets(PromotionCapabilities):
    def get(self,request):
        if not enabled():raise NotFound()
        return Response({'count':1,'next':None,'previous':None,'results':[promotion_snapshot(request.user.organization_id)[1]]})


class BannerApproval(CategoryApprovalView):
    crm_page_permission='banners';policy_setting=POLICY;actions=BANNER_ACTIONS;submit_serializer=BannerSubmit;label='banner'
    def prepare_payload(self,action,submitted,org_id):
        if action==CREATE:return {'details':banner_details(org_id,submitted)}
        row,ev=banner_snapshot(org_id,submitted['banner_id'],True)
        if ev['fingerprint']!=submitted['expected_fingerprint'] or action not in ev['allowed_actions']:raise ApprovalConflict('Banner changed or action unavailable.')
        result={'banner_id':row.pk,'evidence':ev}
        if action==EDIT:result['details']=banner_details(org_id,submitted['details'],row.pk)
        if action==ACTIVATE:
            banner_details(org_id,{k:ev[k] for k in Details().fields},row.pk)
            if row.end_date<timezone.localdate(timezone=ZoneInfo('Asia/Kolkata')):raise ApprovalConflict('Expired banner cannot be activated.')
            if not re.fullmatch(r'#[0-9a-fA-F]{6}',row.background_color) or not re.fullmatch(r'#[0-9a-fA-F]{6}',row.text_color):raise ApprovalConflict('Correct banner colours before activating.')
        return result
    def check_duplicate(self,candidates,action,payload):
        if payload.get('banner_id') and candidates.filter(payload__banner_id=payload['banner_id']).exists():raise ApprovalConflict('A live banner proposal exists.')
        if 'details' in payload and candidates.filter(payload__details__name__iexact=payload['details']['name']).exists():raise ApprovalConflict('A live proposal already uses this banner name.')
    def validate_execution(self,row,org_id):
        p=row.payload;submitted=p['details'] if row.action==CREATE else {'banner_id':p['banner_id'],'expected_fingerprint':p['evidence']['fingerprint']}
        if row.action==EDIT:submitted['details']=p['details']
        if self.prepare_payload(row.action,submitted,org_id)!=p:raise ApprovalConflict('Banner evidence changed.')
        return None if row.action==CREATE else Banner.objects.select_for_update().get(organization_id=org_id,pk=p['banner_id'])
    def apply_operation(self,row,org,actor,validated):
        p=row.payload
        if row.action==CREATE:banner=Banner.objects.create(organization=org,created_by=row.maker,status='Draft',**p['details']);pk=banner.pk
        else:
            banner=validated;pk=banner.pk
            if row.action==DELETE:banner.delete()
            else:
                if row.action==EDIT:
                    for k,v in p['details'].items():setattr(banner,k,v)
                elif row.action==ACTIVATE:banner.status='Active'
                elif row.action==PAUSE:banner.status='Paused'
                # Do not overwrite concurrent public metric increments.
                banner.save(update_fields=[*p['details'].keys(),'updated_at'] if row.action==EDIT else ['status','updated_at'])
        create_audit_log(org,actor,'CREATE' if row.action==CREATE else 'DELETE' if row.action==DELETE else 'UPDATE','Banner',pk,f'{row.action} via approval #{row.pk}.')
        return pk


class BannerDecision(ApprovalDecisionMixin,BannerApproval):pass


class PromotionApproval(CategoryApprovalView):
    crm_page_permission='homepagePromotions';policy_setting=POLICY;actions=(UPDATE,);submit_serializer=PromotionSubmit;label='homepage-promotion'
    def prepare_payload(self,action,submitted,org_id):
        _,ev=promotion_snapshot(org_id,True)
        if ev['fingerprint']!=submitted['expected_fingerprint']:raise ApprovalConflict('Homepage settings changed.')
        details,products=promotion_details(org_id,submitted['details'])
        return {'evidence':ev,'details':details,'products':products}
    def check_duplicate(self,candidates,action,payload):
        if candidates.exists():raise ApprovalConflict('A live homepage promotion proposal exists.')
    def validate_execution(self,row,org_id):
        p=row.payload
        if self.prepare_payload(row.action,{'expected_fingerprint':p['evidence']['fingerprint'],'details':p['details']},org_id)!=p:raise ApprovalConflict('Promotion evidence changed.')
        return None
    def apply_operation(self,row,org,actor,validated):
        obj,_=HomepagePromotionSettings.objects.update_or_create(organization=org,defaults={**row.payload['details'],'updated_by':actor})
        create_audit_log(org,actor,'UPDATE','HomepagePromotionSettings',obj.pk,f'Updated via approval #{row.pk}.')
        return obj.pk


class PromotionDecision(ApprovalDecisionMixin,PromotionApproval):pass
