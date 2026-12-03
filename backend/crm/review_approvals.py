"""Verified customer review intake and independent content moderation."""
import hashlib
import json
from datetime import timedelta
from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework import serializers
from rest_framework.exceptions import NotFound, PermissionDenied, Throttled
from rest_framework.pagination import PageNumberPagination
from rest_framework.response import Response
from rest_framework.views import APIView
from accounts.models import Organization
from accounts.permissions import HasCRMPagePermission
from .business_approvals import ApprovalConflict, ApprovalDecisionMixin, CategoryApprovalView, StrictSerializer, _stage
from .models import ProductReview as Review, Product, Order, CheckoutAllocation as Allocation, OrderShipment, BusinessApprovalRequest as Approval, Notification, AuditLog
from .services import create_audit_log
from .storefront_utils import invalidate_storefront_cache, get_storefront_organization
from .storefront_account_views import IsStorefrontCustomer
from .shipment_approvals import DELIVER

POLICY='REVIEW_APPROVAL_REQUIRED'
MODULE='productReviews'
PUBLISH='PUBLISH_REVIEW'
WITHHOLD='WITHHOLD_REVIEW'
ACTIONS=(PUBLISH, WITHHOLD)
VIOLATIONS=('SPAM','ABUSE','PERSONAL_INFORMATION','IRRELEVANT_CONTENT','FRAUDULENT_PURCHASE','OTHER_POLICY_VIOLATION')


def enabled():
    return bool(getattr(settings,POLICY,False))


def purchase(org_id, order_id, product_id, user_id):
    order=Order.objects.filter(pk=order_id,organization_id=org_id,source_user_id=user_id,customer__organization_id=org_id,status='DELIVERED').first()
    if not order or not user_id or not isinstance(order.crm_data,dict) or order.crm_data.get('source')!='secure-checkout-v1':
        raise ApprovalConflict('An owned, delivered original secure order is required.')
    allocation=Allocation.objects.filter(order=order,organization_id=org_id,actor_id=user_id,state=Allocation.State.COMMITTED).first()
    if not allocation or allocation.expires_at is not None or not allocation.lines.filter(product_id=product_id,product__organization_id=org_id,quantity__gt=0).exists():
        raise ApprovalConflict('Product is not part of the delivered purchase.')
    items=order.crm_data.get('items')
    if not isinstance(items,list) or any(not isinstance(i,dict) or type(i.get('id')) is not int or type(i.get('quantity')) is not int for i in items) or sorted((i['id'],i['quantity']) for i in items)!=sorted(allocation.lines.values_list('product_id','quantity')):
        raise ApprovalConflict('Purchase allocation evidence is inconsistent.')
    shipments=list(OrderShipment.objects.filter(order=order)[:2])
    if len(shipments)!=1:raise ApprovalConflict('Delivery evidence is missing.')
    shipment=shipments[0]
    if shipment.organization_id!=org_id or shipment.status!='DELIVERED' or not shipment.delivered_at or shipment.delivered_at>timezone.now() or not shipment.shipped_at or shipment.shipped_at>shipment.delivered_at:raise ApprovalConflict('Delivery evidence is inconsistent.')
    proof=Approval.objects.filter(organization_id=org_id,module='shipments',action=DELIVER,status=Approval.Status.APPLIED,result_id=shipment.pk,payload__order_id=order.pk,payload__shipment_id=shipment.pk,payload__shipment_after='DELIVERED',payload__allocation_id=allocation.pk,payload__carrier=shipment.carrier,payload__tracking_number=shipment.tracking_number).order_by('-pk').first()
    if not proof or not proof.payload.get('delivery_reference') or not proof.decided_at:raise ApprovalConflict('Approved delivery is required.')
    # Returns and refunds do not erase a genuine purchase or justify suppressing criticism.
    return {'order_id':order.pk,'order_number':order.order_number,'allocation_id':allocation.pk,'delivery_approval_id':proof.pk,'shipment_id':shipment.pk}


class Content(StrictSerializer):
    reviewer_name=serializers.CharField(min_length=2,max_length=100)
    rating=serializers.IntegerField(min_value=1,max_value=5)
    title=serializers.CharField(min_length=3,max_length=120)
    comment=serializers.CharField(min_length=10,max_length=2000)


class Intake(Content):
    order_number=serializers.CharField(max_length=100)


def recalculate(product):
    from django.db.models import Avg, Count
    summary=Review.objects.filter(organization_id=product.organization_id,product=product,status='APPROVED').aggregate(average=Avg('rating'),count=Count('id'))
    product.rating=round(float(summary['average'] or 0),2);product.reviews=summary['count']
    product.save(update_fields=['rating','reviews','updated_at'])


def rate_limit(org_id,user_id):
    if AuditLog.objects.filter(organization_id=org_id,user_id=user_id,entity_type='ProductReview',action__in=['CREATE','UPDATE'],created_at__gte=timezone.now()-timedelta(hours=1)).count()>=10:
        raise Throttled(wait=3600,detail='Maximum ten review submissions or edits per hour.')


@transaction.atomic
def intake(request,org_id,product_id):
    if request.user.organization_id!=org_id:raise PermissionDenied('Customer organization does not match.')
    serializer=Intake(data=request.data);serializer.is_valid(raise_exception=True);data=dict(serializer.validated_data)
    Organization.objects.select_for_update().get(pk=org_id)
    order=Order.objects.filter(organization_id=org_id,source_user=request.user,order_number=data.pop('order_number')).first()
    if not order:raise NotFound()
    purchase(org_id,order.pk,product_id,request.user.pk)
    product=Product.objects.filter(organization_id=org_id,pk=product_id,status='Active',category__is_active=True).first()
    if not product:raise NotFound()
    old=Review.objects.filter(organization_id=org_id,order=order,product=product).first()
    if old:
        if old.customer_user_id==request.user.pk and all(getattr(old,k)==v for k,v in data.items()):return Response({'id':old.pk,'status':old.status,'verified_purchase':old.verified_purchase},status=200)
        raise ApprovalConflict('Review already exists; edit it from My Reviews.')
    rate_limit(org_id,request.user.pk)
    row=Review.objects.create(organization_id=org_id,product=product,order=order,customer_user=request.user,visitor_id=f'customer-{request.user.pk}',verified_purchase=True,status='PENDING',**data)
    create_audit_log(row.organization,request.user,'CREATE','ProductReview',row.pk,'Verified review submitted for moderation.')
    return Response({'id':row.pk,'status':row.status,'verified_purchase':True,'order_number':order.order_number,'detail':'Review submitted for moderation.'},status=201)


class CustomerEdit(APIView):
    permission_classes=[IsStorefrontCustomer]
    @transaction.atomic
    def patch(self,request,pk):
        if not enabled():raise NotFound()
        org=get_storefront_organization()
        if not org or request.user.organization_id!=org.pk:raise NotFound()
        Organization.objects.select_for_update().get(pk=org.pk)
        row=Review.objects.select_for_update().filter(pk=pk,organization=org,customer_user=request.user).first()
        if not row:raise NotFound()
        purchase(org.pk,row.order_id,row.product_id,request.user.pk)
        serializer=Content(data=request.data);serializer.is_valid(raise_exception=True);data=serializer.validated_data
        if all(getattr(row,k)==v for k,v in data.items()):return Response({'id':row.pk,'status':row.status})
        # Per-record cooldown prevents repeated edits to the same row evading the distinct-record budget.
        if row.updated_at>timezone.now()-timedelta(minutes=1):raise Throttled(wait=60,detail='Wait one minute before editing this review.')
        rate_limit(org.pk,request.user.pk)
        for key,value in data.items():setattr(row,key,value)
        row.status='PENDING';row.save(update_fields=[*data,'status','updated_at'])
        product=Product.objects.select_for_update().get(pk=row.product_id,organization=org);recalculate(product)
        create_audit_log(org,request.user,'UPDATE','ProductReview',row.pk,'Customer edited review; publication withdrawn pending new moderation.')
        transaction.on_commit(lambda:invalidate_storefront_cache(org.pk),robust=True)
        return Response({'id':row.pk,'status':row.status})


def snapshot(org_id,pk,lock=False):
    qs=Review.objects.filter(organization_id=org_id,pk=pk,product__organization_id=org_id)
    if lock:qs=qs.select_for_update()
    row=qs.first()
    if not row:raise ApprovalConflict('Review not available.')
    try:proof=purchase(org_id,row.order_id,row.product_id,row.customer_user_id)
    except ApprovalConflict:proof=None
    evidence={'review_id':row.pk,'product_id':row.product_id,'product_name':row.product.name,'reviewer_name':row.reviewer_name,'rating':row.rating,'title':row.title,'comment':row.comment,'status':row.status,'purchase':proof,'updated_at':row.updated_at.isoformat()}
    evidence['allowed_actions']=([PUBLISH] if proof and row.status in ('PENDING','REJECTED') else [])+([WITHHOLD] if row.status in ('PENDING','APPROVED') else [])
    evidence['fingerprint']=hashlib.sha256(json.dumps(evidence,sort_keys=True,separators=(',',':'),ensure_ascii=True).encode()).hexdigest()
    return row,evidence


class Capabilities(APIView):
    permission_classes=[HasCRMPagePermission];crm_page_permission=MODULE
    def get(self,request):return Response({'enabled':enabled(),'stage':_stage(request.user,MODULE) if enabled() else None})


class Targets(Capabilities):
    def get(self,request):
        if not enabled():raise NotFound()
        if _stage(request.user,MODULE)!='MAKER':raise PermissionDenied()
        org=request.user.organization_id;rows=Review.objects.filter(organization_id=org).order_by('-updated_at','-pk')
        search=request.query_params.get('search','').strip()[:100]
        if search:rows=rows.filter(Q(product__name__icontains=search)|Q(title__icontains=search))
        pager=PageNumberPagination();pager.page_size=25;result=[]
        for row in pager.paginate_queryset(rows,request,view=self):
            try:ev=snapshot(org,row.pk)[1]
            except ApprovalConflict:continue
            if ev['allowed_actions']:result.append(ev)
        return pager.get_paginated_response(result)


class Payload(StrictSerializer):
    review_id=serializers.IntegerField(min_value=1,max_value=2**63-1)
    expected_fingerprint=serializers.RegexField(r'\A[0-9a-f]{64}\Z')
    violation=serializers.ChoiceField(choices=VIOLATIONS,required=False)


class Submit(StrictSerializer):
    action=serializers.ChoiceField(choices=ACTIONS)
    payload=serializers.DictField()
    reason=serializers.CharField(min_length=10,max_length=500)
    def validate(self,attrs):
        s=Payload(data=attrs['payload']);s.is_valid(raise_exception=True);attrs['payload']=dict(s.validated_data)
        if (attrs['action']==WITHHOLD)!=('violation' in attrs['payload']):raise serializers.ValidationError('Withholding requires a content-policy violation; publication must not specify one.')
        return attrs


class ReviewApprovalView(CategoryApprovalView):
    crm_page_permission=MODULE;policy_setting=POLICY;actions=ACTIONS;submit_serializer=Submit;label='review'
    def prepare_payload(self,action,submitted,org_id):
        _,ev=snapshot(org_id,submitted['review_id'],lock=True)
        if ev['fingerprint']!=submitted['expected_fingerprint'] or action not in ev['allowed_actions']:raise ApprovalConflict('Review evidence or action changed.')
        return {'review_id':ev['review_id'],'evidence':ev,'violation':submitted.get('violation')}
    def check_duplicate(self,candidates,action,payload):
        if candidates.filter(payload__review_id=payload['review_id']).exists():raise ApprovalConflict('A live moderation proposal already exists.')
    def validate_execution(self,row,org_id):
        review,ev=snapshot(org_id,row.payload['review_id'],lock=True)
        if ev!=row.payload['evidence'] or row.action not in ev['allowed_actions']:raise ApprovalConflict('Review changed; prepare a fresh proposal.')
        return review
    def apply_operation(self,row,org,actor,validated):
        review=validated;review.status='APPROVED' if row.action==PUBLISH else 'REJECTED'
        if row.action==PUBLISH:review.verified_purchase=True
        review.save(update_fields=['status','verified_purchase','updated_at'])
        product=Product.objects.select_for_update().get(pk=review.product_id,organization=org);recalculate(product)
        create_audit_log(org,actor,'UPDATE','ProductReview',review.pk,f'Moderated via approval #{row.pk}; {row.action}.')
        if review.customer_user_id and review.customer_user.email:
            message='Your review was published.' if row.action==PUBLISH else f'Your review was withheld under policy: {row.payload["violation"]}. Contact support for details.'
            Notification.objects.create(organization=org,title='Review moderation update',message=message,notification_type='order',audience='customer',recipient_email=review.customer_user.email,source='review-approval',link='/reviews',metadata={'review_id':review.pk},created_by=actor)
        return review.pk


class ReviewDecisionView(ApprovalDecisionMixin,ReviewApprovalView):pass
