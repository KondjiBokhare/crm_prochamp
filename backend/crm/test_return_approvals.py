"""Local PostgreSQL return intake and independent eligibility decisions; no provider calls."""
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase
from accounts.models import Organization
from . import test_order_fulfillment_approvals as fixtures
from .test_checkout_allocation import CheckoutFixtures
from .models import Order, OrderShipment, CheckoutAllocation as Allocation, BusinessApprovalRequest as Approval, OrderReturnRequest as Return, SecureReturnItem, StockMovement, Notification
from .return_approvals import AUTHORIZE, DECLINE
from .shipment_approvals import DELIVER


@skipUnless(connection.vendor == 'postgresql','Requires PostgreSQL checkout locks')
@override_settings(RETURN_APPROVAL_REQUIRED=True, DELIVERY_APPROVAL_REQUIRED=True, SHIPMENT_APPROVAL_REQUIRED=True,
    ORDER_FULFILLMENT_APPROVAL_REQUIRED=True, SECURE_CHECKOUT_ENABLED=True, PRODUCT_CREATE_APPROVAL_REQUIRED=True,
    COUPON_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False, RAZORPAY_TEST_ENABLED=False,
    RAZORPAY_WEBHOOK_ENABLED=False, CHECKOUT_RESERVATION_TEST_MODE=False, STAFF_TOTP_REQUIRED=True)
class ReturnApprovalTests(CheckoutFixtures, APITestCase):
    url='/api/crm/approvals/returns/'
    write=fixtures.FulfillmentTests.write
    decision=fixtures.FulfillmentTests.decision

    def actor(self,name,role,stage,org=None):
        user, client, secret=fixtures.FulfillmentTests.actor(self,name,role,None,org)
        user.crm_permissions=['returns']; user.approval_authorities={'returns':stage} if stage else {}
        user.save(update_fields=['crm_permissions','approval_authorities'])
        return user,client,secret

    def setUp(self):
        super().setUp()
        result=self.send(); self.assertEqual(result.status_code,201,result.data)
        self.order=Order.objects.get(); self.allocation=Allocation.objects.get()
        self.maker=self.actor('return-maker','OPERATIONS','MAKER')
        self.reviewer=self.actor('return-reviewer','SUPPORT','REVIEWER')
        self.approver=self.actor('return-approver','FINANCE','APPROVER')
        # Seed an already delivered order with the server-generated evidence shape.
        # The preceding shipment tests independently verify actual delivery transitions.
        now=timezone.now()
        self.shipment=OrderShipment.objects.create(organization=self.org,order=self.order,carrier='Test courier',tracking_number='AWB-R',status='DELIVERED',shipped_at=now-timedelta(days=1),delivered_at=now)
        self.proof=Approval.objects.create(organization=self.org,module='shipments',action=DELIVER,status='APPLIED',result_id=self.shipment.pk,
            maker=self.maker[0],reviewer=self.reviewer[0],approver=self.approver[0],maker_reason='Delivered fixture',decided_at=now,expires_at=now+timedelta(days=1),
            payload={'order_id':self.order.pk,'allocation_id':self.allocation.pk,'shipment_id':self.shipment.pk,'shipment_after':'DELIVERED','delivery_reference':'POD-R','cod_collection_reference':'COD-R','carrier':'Test courier','tracking_number':'AWB-R'})
        self.order.status='DELIVERED';self.order.crm_data={**self.order.crm_data,'paymentStatus':'COD collected — staff attested','codCollectionApprovalId':self.proof.pk};self.order.save()
        self.customer_url=f'/api/storefront/account/orders/{self.order.order_number}/returns/'

    def body_return(self,**changes):
        return {'product_id':self.product.pk,'quantity':1,'reason':'DEFECTIVE','description':'Test defect','preferred_resolution':'REFUND',**changes}

    def intake(self,**changes):
        return self.client.post(self.customer_url,self.body_return(**changes),format='json')

    def proposal(self,action=AUTHORIZE):
        result=self.intake();self.assertEqual(result.status_code,201,result.data)
        targets=self.maker[1].get(self.url+'records/?targets=1').data['results'];self.assertEqual(len(targets),1)
        target=targets[0]
        response=self.write(self.maker,self.url,{'action':action,'payload':{'return_id':target['return_id'],'expected_fingerprint':target['fingerprint']},'reason':'Check return eligibility'})
        self.assertEqual(response.status_code,201,response.data);return response.data['id']

    def verify(self,pk):
        result=self.decision(self.reviewer,pk,'verify');self.assertEqual(result.status_code,200,result.data)

    def test_intake_exact_retry_and_quantity_limit(self):
        self.assertEqual(self.client.get(self.customer_url).data['items'][0]['quantity'],2)
        self.assertEqual(self.intake(quantity=3).status_code,409)
        self.assertEqual(self.intake(status='APPROVED').status_code,400)
        response=self.intake();self.assertEqual(response.status_code,201,response.data)
        self.assertEqual(self.intake().status_code,200)
        self.assertEqual(self.intake(quantity=2).status_code,409)
        self.assertEqual(SecureReturnItem.objects.count(),1)
        self.assertEqual(self.client.get(self.customer_url).data['items'],[])

    def test_customer_ownership_and_delivery_required(self):
        other=APIClient();other.force_authenticate(self.make_customer('return-other'))
        self.assertEqual(other.get(self.customer_url).status_code,404)
        self.assertEqual(other.post(self.customer_url,self.body_return(),format='json').status_code,404)
        Order.objects.filter(pk=self.order.pk).update(status='SHIPPED')
        self.assertEqual(self.intake().status_code,409)

    def test_missing_proof_and_expired_window(self):
        OrderShipment.objects.filter(pk=self.shipment.pk).update(delivered_at=timezone.now()-timedelta(days=8),shipped_at=timezone.now()-timedelta(days=9))
        self.assertEqual(self.intake().status_code,409)
        OrderShipment.objects.filter(pk=self.shipment.pk).update(delivered_at=timezone.now(),shipped_at=timezone.now()-timedelta(days=1))
        Approval.objects.filter(pk=self.proof.pk).update(status='REJECTED')
        self.assertEqual(self.intake().status_code,409)

    def test_independent_approval_does_not_refund_or_restore_stock(self):
        pk=self.proposal();self.assertEqual(self.approver[1].get(self.url).data['count'],0)
        self.verify(pk);self.assertEqual(Return.objects.get().status,'REQUESTED')
        result=self.decision(self.approver,pk,'approve');self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(Return.objects.get().status,'APPROVED');self.product.refresh_from_db();self.order.refresh_from_db();self.allocation.refresh_from_db()
        self.assertEqual((self.product.stock,self.order.status,self.allocation.state),(3,'DELIVERED','COMMITTED'))
        self.assertEqual(StockMovement.objects.count(),1)
        self.assertTrue(Notification.objects.filter(source='return-approval',recipient_email=self.customer.email).exists())
        self.assertEqual(self.client.get(self.customer_url).data['requests'][0]['status'],'APPROVED')

    def test_final_decline_and_proposal_rejection_are_distinct(self):
        pk=self.proposal(DECLINE);self.verify(pk)
        result=self.decision(self.approver,pk,'approve');self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(Return.objects.get().status,'REJECTED')

    def test_rejected_proposal_keeps_customer_request(self):
        pk=self.proposal();self.verify(pk);result=self.decision(self.approver,pk,'reject');self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(Return.objects.get().status,'REQUESTED')

    def test_stale_evidence_and_audit_rollback(self):
        pk=self.proposal();self.verify(pk)
        with patch('crm.return_approvals.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(self.approver,pk,'approve')
        self.assertEqual(Return.objects.get().status,'REQUESTED')
        self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')
        OrderShipment.objects.filter(pk=self.shipment.pk).update(tracking_number='CHANGED')
        actor=self.actor('return-new-approver','FINANCE','APPROVER')
        self.assertEqual(self.decision(actor,pk,'approve').status_code,409)

    def test_mfa_direct_write_and_tenant_isolation(self):
        response=self.intake();self.assertEqual(response.status_code,201,response.data);rid=response.data['id']
        self.assertEqual(self.maker[1].patch(f'/api/crm/returns/{rid}/status/',{'status':'APPROVED'},format='json').status_code,409)
        self.assertEqual(self.maker[1].post('/api/crm/returns/',{'order':self.order.pk,'reason':'OTHER'},format='json').status_code,409)
        self.assertEqual(self.reviewer[1].get(self.url+'records/?targets=1').status_code,403)
        target=self.maker[1].get(self.url+'records/?targets=1').data['results'][0]
        payload={'action':AUTHORIZE,'payload':{'return_id':rid,'expected_fingerprint':target['fingerprint']},'reason':'Check evidence'}
        self.assertEqual(self.write(self.maker,self.url,payload,otp=False).status_code,403)
        other=self.actor('return-foreign','OPERATIONS','MAKER',Organization.objects.create(name='Return foreign'))
        self.assertEqual(other[1].get(self.url+'records/').data['results'],[])
        self.assertEqual(self.write(other,self.url,payload).status_code,409)
