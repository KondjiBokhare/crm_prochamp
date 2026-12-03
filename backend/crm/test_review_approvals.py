"""Targeted PostgreSQL tests; delivery evidence fixture, real approval/MFA engine."""
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase, APIClient
from accounts.models import Organization
from .test_checkout_allocation import CheckoutFixtures
from . import test_return_approvals as return_fixtures
from . import test_order_fulfillment_approvals as fulfillment_fixtures
from .models import ProductReview as Review, Order, CheckoutAllocation as Allocation, OrderShipment, BusinessApprovalRequest as Approval, Notification, AuditLog
from .review_approvals import PUBLISH, WITHHOLD
from .shipment_approvals import DELIVER


@skipUnless(connection.vendor=='postgresql','Requires PostgreSQL tenant locks')
@override_settings(REVIEW_APPROVAL_REQUIRED=True,SECURE_CHECKOUT_ENABLED=True,PRODUCT_CREATE_APPROVAL_REQUIRED=True,
    COUPON_APPROVAL_REQUIRED=True,ACTION_QUOTA_ENABLED=False,RAZORPAY_TEST_ENABLED=False,RAZORPAY_WEBHOOK_ENABLED=False,
    CHECKOUT_RESERVATION_TEST_MODE=False,STAFF_TOTP_REQUIRED=True)
class ReviewApprovalTests(CheckoutFixtures, APITestCase):
    url='/api/crm/approvals/product-reviews/'
    write=return_fixtures.ReturnApprovalTests.write
    decision=fulfillment_fixtures.FulfillmentTests.decision

    def actor(self,name,role,stage,org=None):
        user,client,secret=fulfillment_fixtures.FulfillmentTests.actor(self,name,role,None,org)
        user.crm_permissions=['productReviews'];user.approval_authorities={'productReviews':stage} if stage else {}
        user.save(update_fields=['crm_permissions','approval_authorities'])
        return user,client,secret

    def setUp(self):
        super().setUp()
        self.assertEqual(self.send().status_code,201)
        self.order=Order.objects.get(); self.allocation=Allocation.objects.get()
        self.maker=self.actor('review-maker','SUPPORT','MAKER')
        self.reviewer=self.actor('review-reviewer','OPERATIONS','REVIEWER')
        self.approver=self.actor('review-approver','FINANCE','APPROVER')
        now=timezone.now()
        self.shipment=OrderShipment.objects.create(organization=self.org,order=self.order,carrier='Test courier',tracking_number='AWB-RV',status='DELIVERED',shipped_at=now-timedelta(days=1),delivered_at=now)
        self.proof=Approval.objects.create(organization=self.org,module='shipments',action=DELIVER,status='APPLIED',result_id=self.shipment.pk,
            maker=self.maker[0],reviewer=self.reviewer[0],approver=self.approver[0],maker_reason='Delivered fixture',decided_at=now,expires_at=now+timedelta(days=1),
            payload={'order_id':self.order.pk,'allocation_id':self.allocation.pk,'shipment_id':self.shipment.pk,'shipment_after':'DELIVERED','delivery_reference':'POD-RV','cod_collection_reference':'COD-RV','carrier':'Test courier','tracking_number':'AWB-RV'})
        self.order.status='DELIVERED';self.order.crm_data={**self.order.crm_data,'paymentStatus':'COD collected — staff attested','codCollectionApprovalId':self.proof.pk};self.order.save()
        self.public_url=f'/api/storefront/products/{self.product.pk}/reviews/'

    def body_review(self,**kw):
        return {'order_number':self.order.order_number,'reviewer_name':'Test buyer','rating':1,'title':'Not satisfactory','comment':'The product did not perform as expected.',**kw}

    def intake(self,**kw):return self.client.post(self.public_url,self.body_review(**kw),format='json')
    def create_review(self):
        r=self.intake();self.assertEqual(r.status_code,201,r.data);self.review=Review.objects.get();return self.review
    def target(self):
        r=self.maker[1].get(self.url+'targets/');self.assertEqual(r.status_code,200,r.data)
        return next(t for t in r.data['results'] if t['review_id']==self.review.pk)
    def submit(self,action=PUBLISH,target=None,**kw):
        t=target or self.target();return self.write(self.maker,self.url,{'action':action,'payload':{'review_id':t['review_id'],'expected_fingerprint':t['fingerprint'],**kw},'reason':'Verified review content and evidence.'})
    def propose(self,action=PUBLISH,**kw):
        r=self.submit(action,**kw);self.assertEqual(r.status_code,201,r.data);return r.data['id']
    def verify(self,pk):
        r=self.decision(self.reviewer,pk,'verify');self.assertEqual(r.status_code,200,r.data)
    def approve(self,pk):
        self.verify(pk);r=self.decision(self.approver,pk,'approve');self.assertEqual(r.status_code,200,r.data)
    def edit(self,**kw):
        data=self.body_review(**kw);data.pop('order_number');return self.client.patch(f'/api/storefront/account/reviews/{self.review.pk}/',data,format='json')

    def test_verified_intake_and_exact_retry(self):
        self.create_review();self.assertTrue(self.review.verified_purchase);self.assertEqual(self.review.status,'PENDING')
        self.assertEqual(self.intake().status_code,200);self.assertEqual(self.intake(rating=5).status_code,409)
        self.assertEqual(self.intake(verified_purchase=True).status_code,400);self.assertEqual(Review.objects.count(),1)
        self.assertEqual(APIClient().get(self.public_url).data['summary']['count'],0)

    def test_owner_and_delivery_required(self):
        other=APIClient();other.force_authenticate(self.make_customer('review-other'))
        self.assertEqual(other.post(self.public_url,self.body_review(),format='json').status_code,404)
        Order.objects.filter(pk=self.order.pk).update(status='SHIPPED');self.assertEqual(self.intake().status_code,409)
        Order.objects.filter(pk=self.order.pk).update(status='DELIVERED');Approval.objects.filter(pk=self.proof.pk).update(status='REJECTED')
        self.assertEqual(self.intake().status_code,409)

    def test_one_star_can_publish_and_aggregate_only_after_approval(self):
        self.create_review();pk=self.propose();self.assertEqual(self.approver[1].get(self.url).data['count'],0)
        self.verify(pk);self.review.refresh_from_db();self.assertEqual(self.review.status,'PENDING')
        r=self.decision(self.approver,pk,'approve');self.assertEqual(r.status_code,200,r.data)
        self.review.refresh_from_db();self.product.refresh_from_db();self.assertEqual((self.review.status,self.review.rating,self.product.rating,self.product.reviews),('APPROVED',1,1,1))
        self.assertEqual(APIClient().get(self.public_url).data['summary'],{'rating':1.0,'count':1})
        self.assertTrue(Notification.objects.filter(source='review-approval',recipient_email=self.customer.email).exists())

    def test_withhold_requires_policy_and_preserves_content(self):
        self.create_review();self.approve(self.propose());self.assertEqual(self.submit(WITHHOLD).status_code,400)
        self.assertEqual(self.submit(WITHHOLD,violation='LOW_RATING').status_code,400)
        self.approve(self.propose(WITHHOLD,violation='PERSONAL_INFORMATION'))
        self.review.refresh_from_db();self.product.refresh_from_db();self.assertEqual((self.review.status,self.review.rating,self.product.reviews),('REJECTED',1,0))
        self.assertEqual(self.review.comment,self.body_review()['comment'])

    def test_customer_edit_resets_publication_and_stale_proposal(self):
        self.create_review();self.approve(self.propose());pk=self.propose(WITHHOLD,violation='SPAM');self.verify(pk)
        Review.objects.filter(pk=self.review.pk).update(updated_at=timezone.now()-timedelta(minutes=2))
        r=self.edit(rating=2,comment='Updated customer experience.');self.assertEqual(r.status_code,200,r.data)
        self.review.refresh_from_db();self.product.refresh_from_db();self.assertEqual((self.review.status,self.review.rating,self.product.reviews),('PENDING',2,0))
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.assertEqual(APIClient().get(self.public_url).data['summary']['count'],0)

    def test_edit_ownership_and_hourly_budget(self):
        self.create_review();other=APIClient();other.force_authenticate(self.make_customer('review-edit-other'))
        self.assertEqual(other.patch(f'/api/storefront/account/reviews/{self.review.pk}/',{},format='json').status_code,404)
        self.assertEqual(self.edit(rating=3).status_code,429)
        Review.objects.filter(pk=self.review.pk).update(updated_at=timezone.now()-timedelta(minutes=2))
        for _ in range(9):AuditLog.objects.create(organization=self.org,user=self.customer,action='UPDATE',entity_type='ProductReview')
        self.assertEqual(self.edit(rating=3).status_code,429)

    def test_direct_write_mfa_and_cross_tenant_blocked(self):
        self.create_review();self.assertEqual(self.maker[1].patch(f'/api/crm/product-reviews/{self.review.pk}/status/',{'status':'APPROVED'},format='json').status_code,409)
        t=self.target();p={'action':PUBLISH,'payload':{'review_id':t['review_id'],'expected_fingerprint':t['fingerprint']},'reason':'Check review evidence'}
        self.assertEqual(self.write(self.maker,self.url,p,otp=False).status_code,403)
        other=self.actor('review-foreign','SUPPORT','MAKER',Organization.objects.create(name='Foreign reviews'))
        self.assertEqual(other[1].get(self.url+'targets/').data['results'],[]);self.assertEqual(self.write(other,self.url,p).status_code,409)

    def test_audit_failure_rolls_back_publication(self):
        self.create_review();pk=self.propose();self.verify(pk)
        with patch('crm.review_approvals.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(self.approver,pk,'approve')
        self.review.refresh_from_db();self.product.refresh_from_db();self.assertEqual((self.review.status,self.product.reviews),('PENDING',0))
        self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')
