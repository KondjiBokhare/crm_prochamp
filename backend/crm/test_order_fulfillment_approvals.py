"""Targeted local PostgreSQL tests for authorization; no provider calls."""
import uuid
from unittest import skipUnless
from unittest.mock import patch
import pyotp
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase
from accounts.models import Organization, User, TotpDevice
from accounts.mfa_service import cipher
from accounts.views import issue_session_tokens
from .test_checkout_allocation import CheckoutFixtures
from .models import Order, CheckoutAllocation as Allocation, RazorpayAttempt, StockMovement, OrderActivityEvent, BusinessApprovalRequest as Approval


@skipUnless(connection.vendor == 'postgresql','Requires PostgreSQL checkout locks')
@override_settings(ORDER_FULFILLMENT_APPROVAL_REQUIRED=True, SECURE_CHECKOUT_ENABLED=True,
    PRODUCT_CREATE_APPROVAL_REQUIRED=True, COUPON_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False,
    RAZORPAY_TEST_ENABLED=False, RAZORPAY_WEBHOOK_ENABLED=False, CHECKOUT_RESERVATION_TEST_MODE=False, STAFF_TOTP_REQUIRED=True)
class FulfillmentTests(CheckoutFixtures, APITestCase):
    url='/api/crm/approvals/orders/'

    def setUp(self):
        super().setUp()
        result=self.send(); self.assertEqual(result.status_code,201,result.data)
        self.order=Order.objects.get(); self.allocation=Allocation.objects.get()
        self.maker=self.actor('maker','OPERATIONS','MAKER')
        self.reviewer=self.actor('reviewer','SUPPORT','REVIEWER')
        self.approver=self.actor('approver','FINANCE','APPROVER')
        self.fingerprint=self.maker[1].get(self.url+'targets/').data['results'][0]['fingerprint']

    def actor(self,name,role,stage,org=None):
        user=User.objects.create_user(email=f'fulfill-{name}@example.com',organization=org or self.org,
            role=role,crm_permissions=['orders','shipments'],approval_authorities={'orders':stage} if stage else {})
        secret=pyotp.random_base32()
        TotpDevice.objects.create(user=user,confirmed_at=timezone.now(),encrypted_secret=cipher().encrypt(secret.encode()).decode())
        token,_=issue_session_tokens(user,mfa_verified=True)
        client=APIClient();client.credentials(HTTP_AUTHORIZATION='Bearer '+token)
        return user,client,secret

    def payload(self,**changes):
        return {'order_id':self.order.pk,'expected_updated_at':self.order.updated_at.isoformat(),'expected_fingerprint':self.fingerprint,**changes}

    def write(self,actor,path,body,*,key=None,otp=True):
        return actor[1].post(path,body,format='json',HTTP_IDEMPOTENCY_KEY=str(key or uuid.uuid4()),HTTP_X_ACTION_OTP=pyotp.TOTP(actor[2]).now() if otp else '')

    def submit(self,actor=None,payload=None,**kw):
        return self.write(actor or self.maker,self.url,{'action':'AUTHORIZE_FULFILLMENT','payload':self.payload() if payload is None else payload,'reason':'Prepare shipment'},**kw)

    def decision(self,actor,pk,decision,**kw):
        return self.write(actor,f'{self.url}{pk}/decision/',{'decision':decision,'note':'Checked order evidence'},**kw)

    def proposal(self):
        response=self.submit();self.assertEqual(response.status_code,201,response.data);return response.data['id']

    def verify(self,pk):
        response=self.decision(self.reviewer,pk,'verify');self.assertEqual(response.status_code,200,response.data)

    def test_three_stages_cross_department_and_replay_without_stock_mutation(self):
        pk=self.proposal();self.assertEqual(self.approver[1].get(self.url).data['count'],0)
        self.verify(pk);self.order.refresh_from_db();self.assertEqual(self.order.status,'CONFIRMED')
        key=uuid.uuid4();response=self.decision(self.approver,pk,'approve',key=key)
        self.assertEqual(response.status_code,200,response.data);self.assertEqual(response.data['status'],'APPLIED')
        replay=self.decision(self.approver,pk,'approve',key=key,otp=False);self.assertEqual(replay.status_code,200,replay.data)
        self.order.refresh_from_db();self.product.refresh_from_db();self.allocation.refresh_from_db()
        self.assertEqual((self.order.status,self.product.stock,self.allocation.state),('PROCESSING',3,'COMMITTED'))
        self.assertEqual(StockMovement.objects.count(),1);self.assertEqual(OrderActivityEvent.objects.filter(order=self.order).count(),1)
        self.assertEqual(self.order.crm_data['paymentStatus'],'Pay on delivery')

    def test_final_rejection_keeps_order_confirmed(self):
        pk=self.proposal();self.verify(pk);result=self.decision(self.approver,pk,'reject')
        self.assertEqual(result.status_code,200,result.data);self.order.refresh_from_db();self.assertEqual(self.order.status,'CONFIRMED')
        self.assertFalse(OrderActivityEvent.objects.filter(order=self.order).exists())

    def test_mfa_and_stage_and_tenant_controls(self):
        self.assertEqual(self.submit(otp=False).status_code,403)
        self.assertEqual(self.submit(actor=self.reviewer).status_code,403)
        other=self.actor('foreign','OPERATIONS','MAKER',Organization.objects.create(name='Other fulfillment tenant'))
        self.assertEqual(self.submit(actor=other).status_code,409)
        self.assertEqual(self.reviewer[1].get(self.url+'targets/').status_code,403)
        self.assertEqual(other[1].get(self.url+'targets/').data['results'],[])
        reader=self.actor('reader','OPERATIONS',None)
        self.assertEqual(reader[1].get(self.url).status_code,403)
        self.assertEqual(reader[1].get(self.url+'capabilities/').data,{'enabled':True,'stage':None})

    def test_targets_and_strict_submission(self):
        response=self.maker[1].get(self.url+'targets/');self.assertEqual(response.status_code,200,response.data)
        row=response.data['results'][0];self.assertEqual(row['order_id'],self.order.pk);self.assertEqual(row['items'][0]['quantity'],2)
        self.assertNotIn('phone',row);self.assertNotIn('address',row)
        self.assertEqual(self.submit(payload=self.payload(status='SHIPPED')).status_code,400)
        self.assertEqual(self.submit(payload=self.payload(expected_updated_at='2000-01-01T00:00:00Z')).status_code,409)

    def test_duplicate_pending_and_stale_address(self):
        pk=self.proposal(); second=self.actor('second','OPERATIONS','MAKER')
        self.assertEqual(self.submit(actor=second).status_code,409)
        self.verify(pk)
        details={**self.order.crm_data,'address':{**self.order.crm_data['address'],'line':'Changed address'}}
        Order.objects.filter(pk=self.order.pk).update(crm_data=details) # even without timestamp change
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.order.refresh_from_db();self.assertEqual(self.order.status,'CONFIRMED')

    def test_unpaid_allocation_not_eligible(self):
        self.allocation.state='HELD';self.allocation.save(update_fields=['state'])
        self.assertEqual(self.maker[1].get(self.url+'targets/').data['results'],[])
        self.assertEqual(self.submit().status_code,409)

    def test_paid_gateway_evidence_required_not_json_label_alone(self):
        d={**self.order.crm_data,'paymentMethod':'UPI','paymentStatus':'Paid — Razorpay Test Mode','paymentProvider':'Razorpay','paymentTestMode':True}
        Order.objects.filter(pk=self.order.pk).update(crm_data=d)
        self.assertEqual(self.maker[1].get(self.url+'targets/').data['results'],[])
        # Recorded capture fixture: actual gateway verification covered in payment tests.
        attempt=RazorpayAttempt.objects.create(allocation=self.allocation,receipt='fulfillment-fixture',key_id='rzp_test_fixture',amount=200000,
            gateway_order_id='order_fixture',gateway_payment_id='pay_fixture',state='PAID')
        targets=self.maker[1].get(self.url+'targets/').data['results'];self.assertEqual(len(targets),1)
        self.fingerprint=targets[0]['fingerprint']
        pk=self.proposal();self.verify(pk)
        attempt.amount=1;attempt.save(update_fields=['amount'])
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)

    def test_paid_order_can_be_authorized_without_second_deduction(self):
        d={**self.order.crm_data,'paymentMethod':'UPI','paymentStatus':'Paid — Razorpay Test Mode','paymentProvider':'Razorpay','paymentTestMode':True}
        Order.objects.filter(pk=self.order.pk).update(crm_data=d)
        RazorpayAttempt.objects.create(allocation=self.allocation,receipt='paid-fixture',key_id='rzp_test_fixture',amount=200000,
            gateway_order_id='order_paidfixture',gateway_payment_id='pay_paidfixture',state='PAID')
        self.fingerprint=self.maker[1].get(self.url+'targets/').data['results'][0]['fingerprint']
        pk=self.proposal();self.verify(pk);self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        self.order.refresh_from_db();self.product.refresh_from_db()
        self.assertEqual((self.order.status,self.product.stock),('PROCESSING',3))
        self.assertEqual(RazorpayAttempt.objects.get().state,'PAID')

    def test_direct_update_and_shipping_still_blocked_after_approval(self):
        self.assertEqual(self.maker[1].patch(f'/api/crm/orders/{self.order.order_number}/',{'status':'PROCESSING'},format='json').status_code,409)
        pk=self.proposal();self.verify(pk);self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        result=self.maker[1].post('/api/crm/shipments/',{'order':self.order.pk,'carrier':'Test','tracking_number':'TEST-123'},format='json')
        self.assertEqual(result.status_code,409,result.data)

    def test_audit_failure_rolls_back_final_transition(self):
        pk=self.proposal();self.verify(pk)
        with patch('crm.order_fulfillment_approvals.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(self.approver,pk,'approve')
        self.order.refresh_from_db();self.assertEqual(self.order.status,'CONFIRMED')
        self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')
        self.assertFalse(OrderActivityEvent.objects.filter(order=self.order).exists())

    def test_disabled_policy_fails_closed(self):
        with override_settings(ORDER_FULFILLMENT_APPROVAL_REQUIRED=False):
            self.assertEqual(self.maker[1].get(self.url+'capabilities/').data,{'enabled':False,'stage':None})
            self.assertEqual(self.submit().status_code,404)

    def cancellation_target(self):
        response=self.maker[1].get(self.url+'targets/?action=CANCEL_UNPACKED_COD')
        self.assertEqual(response.status_code,200,response.data)
        return next(t for t in response.data['results'] if t['order_id']==self.order.pk)

    def cancel_submit(self, target=None, **kw):
        t=target or self.cancellation_target()
        return self.write(self.maker,self.url,{'action':'CANCEL_UNPACKED_COD',
            'payload':{'order_id':t['order_id'],'expected_updated_at':t['expected_updated_at'],'expected_fingerprint':t['fingerprint']},
            'reason':'Customer requested cancellation; physical goods saleable'},**kw)

    def test_cancellation_three_stages_restores_stock_and_coupon_once(self):
        from .models import Notification
        coupon=self.coupon()
        result=self.send(self.body(coupon_code='SAVE',expected_total='1900.00'));self.assertEqual(result.status_code,201,result.data)
        self.order=Order.objects.exclude(pk=self.order.pk).get();self.allocation=Allocation.objects.get(order=self.order)
        response=self.cancel_submit();self.assertEqual(response.status_code,201,response.data);pk=response.data['id']
        self.verify(pk);self.product.refresh_from_db();coupon.refresh_from_db();self.order.refresh_from_db()
        self.assertEqual((self.order.status,self.product.stock,coupon.used_count),('CONFIRMED',1,1))
        key=uuid.uuid4();response=self.decision(self.approver,pk,'approve',key=key);self.assertEqual(response.status_code,200,response.data)
        replay=self.decision(self.approver,pk,'approve',key=key,otp=False);self.assertEqual(replay.status_code,200,replay.data)
        self.product.refresh_from_db();coupon.refresh_from_db();self.order.refresh_from_db();self.allocation.refresh_from_db()
        self.assertEqual((self.order.status,self.product.stock,coupon.used_count,self.allocation.state),('CANCELLED',3,0,'RELEASED'))
        self.assertEqual(self.order.crm_data['paymentStatus'],'Cancelled — no COD collection')
        self.assertEqual(StockMovement.objects.filter(movement_type='CHECKOUT_CANCEL').count(),1)
        self.assertEqual(Notification.objects.filter(source='order-status',metadata__order_id=self.order.pk,metadata__order_status='CANCELLED').count(),1)
        self.assertFalse(any(t['order_id']==self.order.pk for t in self.maker[1].get(self.url+'targets/?action=CANCEL_UNPACKED_COD').data['results']))

    def test_cancellation_rejection_leaves_allocation_committed(self):
        result=self.cancel_submit();self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk)
        self.assertEqual(self.decision(self.approver,pk,'reject').status_code,200)
        self.order.refresh_from_db();self.allocation.refresh_from_db();self.product.refresh_from_db()
        self.assertEqual((self.order.status,self.allocation.state,self.product.stock),('CONFIRMED','COMMITTED',3))

    def test_cancellation_stale_order_cannot_restore_stock(self):
        result=self.cancel_submit();self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk)
        Order.objects.filter(pk=self.order.pk).update(status='PROCESSING')
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,3)
        self.assertFalse(StockMovement.objects.filter(movement_type='CHECKOUT_CANCEL').exists())

    def test_paid_cancellation_requires_refund_reconciliation(self):
        target=self.cancellation_target()
        d={**self.order.crm_data,'paymentMethod':'UPI','paymentStatus':'Paid — Razorpay Test Mode','paymentProvider':'Razorpay','paymentTestMode':True}
        Order.objects.filter(pk=self.order.pk).update(crm_data=d)
        RazorpayAttempt.objects.create(allocation=self.allocation,receipt='cancel-paid-fixture',key_id='rzp_test_fixture',amount=200000,
            gateway_order_id='order_cancelpaid',gateway_payment_id='pay_cancelpaid',state='PAID')
        self.assertEqual(self.maker[1].get(self.url+'targets/?action=CANCEL_UNPACKED_COD').data['results'],[])
        self.assertEqual(self.cancel_submit(target).status_code,409)
        self.allocation.refresh_from_db();self.product.refresh_from_db()
        self.assertEqual((self.allocation.state,self.product.stock),('COMMITTED',3))

    def test_existing_packing_record_blocks_cancellation(self):
        from .models import OrderShipment
        target=self.cancellation_target()
        OrderShipment.objects.create(organization=self.org,order=self.order,carrier='Test',tracking_number='CANCEL-BLOCK',status='PREPARING')
        self.assertEqual(self.cancel_submit(target).status_code,409)
        self.assertEqual(self.maker[1].get(self.url+'targets/?action=CANCEL_UNPACKED_COD').data['results'],[])

    def test_cancellation_audit_failure_rolls_back_stock_and_status(self):
        result=self.cancel_submit();self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk)
        with patch('crm.order_fulfillment_approvals.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(self.approver,pk,'approve')
        self.order.refresh_from_db();self.product.refresh_from_db();self.allocation.refresh_from_db()
        self.assertEqual((self.order.status,self.product.stock,self.allocation.state),('CONFIRMED',3,'COMMITTED'))
        self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')
        self.assertFalse(StockMovement.objects.filter(movement_type='CHECKOUT_CANCEL').exists())

    def paid_refund_fixture(self):
        scope=override_settings(DEBUG=True, RAZORPAY_TEST_ENABLED=True, RAZORPAY_REFUND_ENABLED=True,
            RAZORPAY_KEY_ID='rzp_test_fixture', RAZORPAY_KEY_SECRET='fixture-only')
        scope.enable(); self.addCleanup(scope.disable)
        details={**self.order.crm_data,'paymentMethod':'UPI','paymentStatus':'Paid — Razorpay Test Mode',
                 'paymentProvider':'Razorpay','paymentTestMode':True}
        Order.objects.filter(pk=self.order.pk).update(crm_data=details)
        self.order.refresh_from_db()
        self.attempt=RazorpayAttempt.objects.create(allocation=self.allocation,receipt='refund-fixture',key_id='rzp_test_fixture',amount=200000,
            gateway_order_id='order_refundfixture',gateway_payment_id='pay_refundfixture',state='PAID')
        target=self.maker[1].get(self.url+'targets/?action=CANCEL_UNPACKED_PAID').data['results'][0]
        return {'order_id':target['order_id'],'expected_updated_at':target['expected_updated_at'],'expected_fingerprint':target['fingerprint']}

    def refund_proposal(self):
        target=self.paid_refund_fixture()
        result=self.write(self.maker,self.url,{'action':'CANCEL_UNPACKED_PAID','payload':target,'reason':'Customer cancellation'})
        self.assertEqual(result.status_code,201,result.data)
        self.verify(result.data['id'])
        return result.data['id']

    def authorized_refund(self):
        from .models import RazorpayRefund
        pk=self.refund_proposal()
        result=self.decision(self.approver,pk,'approve')
        self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(result.data['status'],'APPLIED')
        return RazorpayRefund.objects.get(approval_id=pk)

    def remote_refund(self,row,status='processed'):
        return {'id':'rfnd_fixture','payment_id':self.attempt.gateway_payment_id,'amount':row.amount,
                'currency':'INR','receipt':row.receipt,'status':status}

    def remote_payment(self,refunded=False):
        return {'id':self.attempt.gateway_payment_id,'order_id':self.attempt.gateway_order_id,'amount':self.attempt.amount,
                'currency':'INR','captured':True,'status':'refunded' if refunded else 'captured',
                'amount_refunded':self.attempt.amount if refunded else 0,'refund_status':'full' if refunded else None}

    def assert_refund_held(self):
        self.order.refresh_from_db();self.product.refresh_from_db();self.allocation.refresh_from_db()
        self.assertEqual((self.order.status,self.product.stock,self.allocation.state),('CONFIRMED',3,'COMMITTED'))
        self.assertFalse(StockMovement.objects.filter(movement_type='CHECKOUT_CANCEL').exists())

    def test_paid_refund_authorization_only_and_no_fulfillment(self):
        with patch('crm.razorpay_service.gateway') as remote:
            row=self.authorized_refund()
            remote.assert_not_called()
        self.assertEqual(row.state,'QUEUED');self.assert_refund_held()
        self.assertEqual(self.maker[1].get(self.url+'targets/').data['results'],[])
        self.assertEqual(self.maker[1].get(self.url+'targets/?action=CANCEL_UNPACKED_PAID').data['results'],[])

    def test_refund_rejection_does_not_queue(self):
        from .models import RazorpayRefund
        pk=self.refund_proposal()
        self.assertEqual(self.decision(self.approver,pk,'reject').status_code,200)
        self.assertFalse(RazorpayRefund.objects.exists());self.assert_refund_held()

    def test_verified_refund_restores_once(self):
        from .razorpay_refunds import process_refund
        row=self.authorized_refund(); remote=self.remote_refund(row)
        with patch('crm.razorpay_service.gateway',side_effect=[self.remote_payment(),remote,remote,self.remote_payment(True)]) as calls:
            self.assertTrue(process_refund(row.pk));self.assertFalse(process_refund(row.pk))
            self.assertEqual(calls.call_count,4)
            self.assertEqual(calls.call_args_list[1].args,('POST','payments/pay_refundfixture/refund',{'amount':200000,'speed':'normal','receipt':row.receipt}))
        row.refresh_from_db();self.order.refresh_from_db();self.product.refresh_from_db();self.allocation.refresh_from_db()
        self.assertEqual((row.state,self.order.status,self.product.stock,self.allocation.state),('PROCESSED','CANCELLED',5,'RELEASED'))
        self.assertEqual(StockMovement.objects.filter(movement_type='CHECKOUT_CANCEL').count(),1)

    def test_timeout_recovers_without_second_post(self):
        from .models import RazorpayRefund
        from .razorpay_refunds import process_refund
        from .checkout_service import CheckoutUnavailable
        row=self.authorized_refund();remote=self.remote_refund(row)
        with patch('crm.razorpay_service.gateway',side_effect=[self.remote_payment(),CheckoutUnavailable()]):
            self.assertFalse(process_refund(row.pk))
        row.refresh_from_db();self.assertEqual(row.state,'CREATING');self.assert_refund_held()
        RazorpayRefund.objects.filter(pk=row.pk).update(next_attempt_at=timezone.now())
        with patch('crm.razorpay_service.gateway',side_effect=[{'count':1,'items':[remote]},remote,self.remote_payment(True)]) as calls:
            self.assertTrue(process_refund(row.pk));self.assertTrue(all(c.args[0]=='GET' for c in calls.call_args_list))
        row.refresh_from_db();self.assertEqual(row.state,'PROCESSED')

    def test_wrong_refund_amount_keeps_stock_held(self):
        from .razorpay_refunds import process_refund
        row=self.authorized_refund();remote={**self.remote_refund(row),'amount':1}
        with patch('crm.razorpay_service.gateway',side_effect=[self.remote_payment(),remote]):
            self.assertFalse(process_refund(row.pk))
        row.refresh_from_db();self.assertEqual(row.state,'REVIEW');self.assert_refund_held()

    def test_pending_gateway_refund_keeps_stock_held(self):
        from .razorpay_refunds import process_refund
        row=self.authorized_refund();remote=self.remote_refund(row,'pending')
        with patch('crm.razorpay_service.gateway',side_effect=[self.remote_payment(),remote,remote]):
            self.assertFalse(process_refund(row.pk))
        row.refresh_from_db();self.assertEqual(row.state,'PENDING');self.assert_refund_held()

    @override_settings(SHIPMENT_APPROVAL_REQUIRED=True)
    def test_packed_paid_refund_waits_for_verified_processing(self):
        from .models import OrderShipment, RazorpayRefund
        from .razorpay_refunds import process_refund
        from .test_shipment_approvals import ShipmentApprovalTests
        self.paid_refund_fixture()
        self.fingerprint=self.maker[1].get(self.url+'targets/').data['results'][0]['fingerprint']
        pk=self.proposal(); self.verify(pk)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        sm,sr,sa=[ShipmentApprovalTests.actor(self,'packed-'+stage.lower(),role,stage,module='shipments') for role,stage in [('OPERATIONS','MAKER'),('SUPPORT','REVIEWER'),('FINANCE','APPROVER')]]
        path='/api/crm/approvals/shipments/'
        t=sm[1].get(path+'targets/').data['results'][0]
        r=self.write(sm,path,{'action':'CONFIRM_PACKING','payload':{'order_id':t['order_id'],'expected_updated_at':t['expected_updated_at'],
            'expected_fingerprint':t['fingerprint'],'carrier':'Test courier','tracking_number':'AWB-REFUND','packing_reference':'PACK-REFUND'},'reason':'Pack goods'})
        self.assertEqual(r.status_code,201,r.data)
        for actor,decision in [(sr,'verify'),(sa,'approve')]:
            result=self.write(actor,f'{path}{r.data["id"]}/decision/',{'decision':decision,'note':'Checked'}); self.assertEqual(result.status_code,200,result.data)
        cm,cr,ca=[self.actor('packed-cancel-'+stage.lower(),role,stage) for role,stage in [('OPERATIONS','MAKER'),('SUPPORT','REVIEWER'),('FINANCE','APPROVER')]]
        t=cm[1].get(self.url+'targets/?action=CANCEL_PACKED_PAID').data['results'][0]
        result=self.write(cm,self.url,{'action':'CANCEL_PACKED_PAID','payload':{'order_id':t['order_id'],'expected_updated_at':t['expected_updated_at'],
            'expected_fingerprint':t['fingerprint'],'warehouse_reference':'UNPACK-REFUND','all_items_saleable':True},'reason':'Cancel packed paid order'})
        self.assertEqual(result.status_code,201,result.data); pk=result.data['id']
        self.assertEqual(self.decision(cr,pk,'verify').status_code,200)
        self.assertEqual(self.decision(ca,pk,'approve').status_code,200)
        row=RazorpayRefund.objects.get(approval_id=pk); self.product.refresh_from_db()
        self.assertEqual((row.state,self.product.stock,OrderShipment.objects.get().status,Allocation.objects.get().state),('QUEUED',3,'PREPARING','COMMITTED'))
        self.assertEqual(sm[1].get(path+'targets/').data['results'],[])
        remote=self.remote_refund(row)
        with patch('crm.razorpay_service.gateway',side_effect=[self.remote_payment(),remote,remote,self.remote_payment(True)]):
            self.assertTrue(process_refund(row.pk)); self.assertFalse(process_refund(row.pk))
        row.refresh_from_db(); self.product.refresh_from_db(); self.order.refresh_from_db()
        self.assertEqual((row.state,self.product.stock,self.order.status,OrderShipment.objects.get().status,Allocation.objects.get().state),('PROCESSED',5,'CANCELLED','CANCELLED','RELEASED'))
