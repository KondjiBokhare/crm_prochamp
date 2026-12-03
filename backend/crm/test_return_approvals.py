"""Local PostgreSQL return intake and independent eligibility decisions; no provider calls."""
from datetime import datetime, timedelta, timezone as utc_timezone
from types import SimpleNamespace
import pyotp
from unittest import skipUnless
from unittest.mock import patch
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase
from accounts.models import Organization, TotpDevice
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
    decision=fixtures.FulfillmentTests.decision

    def write(self, actor, path, body, *, key=None, otp=True):
        if not otp:
            return fixtures.FulfillmentTests.write(self, actor, path, body, key=key, otp=False)
        # Consecutive actions in a fast test need distinct real TOTP counters.
        # Advance only the action-MFA clock; never reset the device or bypass
        # the production verifier. Business timestamps retain real time.
        import uuid
        totp = pyotp.TOTP(actor[2])
        last = TotpDevice.objects.get(user=actor[0]).last_counter
        counter = max(int(timezone.now().timestamp()) // totp.interval, last + 1)
        instant = datetime.fromtimestamp(counter * totp.interval + 1, tz=utc_timezone.utc)
        with patch('accounts.action_mfa.timezone', SimpleNamespace(now=lambda: instant)):
            return actor[1].post(path, body, format='json',
                HTTP_IDEMPOTENCY_KEY=str(key or uuid.uuid4()),
                HTTP_X_ACTION_OTP=totp.generate_otp(counter))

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

    def warehouse_target(self, action):
        response=self.maker[1].get(self.url+f'records/?targets=1&action={action}')
        self.assertEqual(response.status_code,200,response.data)
        return response.data['results']

    def warehouse_submit(self, action, target, **changes):
        from .return_approvals import RECEIVE
        data={'return_id':target['return_id'],'expected_fingerprint':target['fingerprint']}
        if action==RECEIVE:
            data.update(receipt_reference='WH-R-001',received_quantity=1,serial_mode='SERIALIZED',serial_numbers=['SN-001'],physically_received=True)
        else:
            data.update(inspection_reference='QC-R-001',identity_reference='MATCH-001',saleable_quantity=0,damaged_quantity=1,hold_quantity=0,findings='Defect confirmed',identity_checked=True)
        data.update(changes)
        return self.write(self.maker,self.url,{'action':action,'payload':data,'reason':'Warehouse evidence verified'})

    def pickup_approved(self):
        pk=self.proposal();self.verify(pk)
        result=self.decision(self.approver,pk,'approve');self.assertEqual(result.status_code,200,result.data)
        return pk

    def receipt_approved(self):
        from .return_approvals import RECEIVE
        self.pickup_approved()
        result=self.warehouse_submit(RECEIVE,self.warehouse_target(RECEIVE)[0]);self.assertEqual(result.status_code,201,result.data)
        pk=result.data['id'];self.verify(pk)
        result=self.decision(self.approver,pk,'approve');self.assertEqual(result.status_code,200,result.data)
        return pk

    def test_warehouse_full_lifecycle_with_no_financial_or_stock_mutation(self):
        import uuid
        from .models import SecureReturnReceipt, SecureReturnInspection, RazorpayRefund
        from .return_approvals import RECEIVE, INSPECT
        self.pickup_approved()
        before=Order.objects.get().crm_data
        self.assertEqual(self.warehouse_target(INSPECT),[])
        target=self.warehouse_target(RECEIVE)[0]
        result=self.warehouse_submit(RECEIVE,target);self.assertEqual(result.status_code,201,result.data);pk=result.data['id']
        self.verify(pk);self.assertFalse(SecureReturnReceipt.objects.exists())
        key=uuid.uuid4();result=self.decision(self.approver,pk,'approve',key=key);self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(self.decision(self.approver,pk,'approve',key=key,otp=False).status_code,200)
        self.assertEqual(SecureReturnReceipt.objects.count(),1)
        self.assertEqual(Return.objects.get().status,'ITEM_RECEIVED')
        self.assertEqual(self.warehouse_target(RECEIVE),[])
        target=self.warehouse_target(INSPECT)[0];self.assertEqual(target['serial_numbers'],['SN-001'])
        result=self.warehouse_submit(INSPECT,target);self.assertEqual(result.status_code,201,result.data);pk=result.data['id']
        self.verify(pk);self.assertFalse(SecureReturnInspection.objects.exists())
        key=uuid.uuid4();result=self.decision(self.approver,pk,'approve',key=key);self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(self.decision(self.approver,pk,'approve',key=key,otp=False).status_code,200)
        inspection=SecureReturnInspection.objects.get();self.assertEqual((inspection.saleable_quantity,inspection.damaged_quantity,inspection.hold_quantity),(0,1,0))
        self.assertEqual(Return.objects.get().status,'INSPECTED');self.assertEqual(self.warehouse_target(INSPECT),[])
        self.product.refresh_from_db();self.order.refresh_from_db();self.allocation.refresh_from_db()
        self.assertEqual((self.product.stock,self.order.status,self.order.crm_data,self.allocation.state),(3,'DELIVERED',before,'COMMITTED'))
        self.assertEqual(StockMovement.objects.count(),1);self.assertFalse(RazorpayRefund.objects.exists())
        public=self.client.get(self.customer_url).data['requests'][0]
        self.assertEqual((public['status'],public['received_quantity'],public['damaged_quantity']),('INSPECTED',1,1))
        self.assertNotIn('serial_numbers',public);self.assertNotIn('identity_reference',public)
        self.assertEqual(Notification.objects.filter(source='return-approval').count(),3)

    def test_warehouse_receipt_needs_exact_quantity_and_serial_evidence(self):
        from .return_approvals import RECEIVE
        self.pickup_approved();target=self.warehouse_target(RECEIVE)[0]
        self.assertEqual(self.warehouse_submit(RECEIVE,target,received_quantity=2,serial_numbers=['A','B']).status_code,409)
        for changes in [{'physically_received':False},{'serial_numbers':[]},{'serial_numbers':['A','a']},{'serial_mode':'NON_SERIALIZED'},{'stock':5}]:
            self.assertEqual(self.warehouse_submit(RECEIVE,target,**changes).status_code,400,changes)
        response=self.warehouse_submit(RECEIVE,target,serial_mode='NON_SERIALIZED',serial_numbers=[])
        self.assertEqual(response.status_code,201,response.data)
        self.assertEqual(self.warehouse_submit(RECEIVE,target).status_code,409)

    def test_warehouse_requires_applied_pickup_not_status_string(self):
        from .return_approvals import RECEIVE, INSPECT
        pk=self.pickup_approved();target=self.warehouse_target(RECEIVE)[0]
        Approval.objects.filter(pk=pk).update(status='REJECTED')
        self.assertEqual(self.warehouse_target(RECEIVE),[])
        self.assertEqual(self.warehouse_submit(RECEIVE,target).status_code,409)
        Return.objects.update(status='ITEM_RECEIVED')
        self.assertEqual(self.warehouse_target(INSPECT),[])

    def test_inspection_condition_counts_and_attestation(self):
        from .return_approvals import INSPECT
        self.receipt_approved();target=self.warehouse_target(INSPECT)[0]
        self.assertEqual(self.warehouse_submit(INSPECT,target,saleable_quantity=1).status_code,409)
        self.assertEqual(self.warehouse_submit(INSPECT,target,damaged_quantity=0).status_code,409)
        self.assertEqual(self.warehouse_submit(INSPECT,target,identity_checked=False).status_code,400)
        self.assertEqual(self.warehouse_submit(INSPECT,target,refund_amount=1000).status_code,400)
        response=self.warehouse_submit(INSPECT,target,damaged_quantity=0,hold_quantity=1)
        self.assertEqual(response.status_code,201,response.data)

    def test_inspection_stale_receipt_blocks_final_decision(self):
        from .models import SecureReturnReceipt, SecureReturnInspection
        from .return_approvals import INSPECT
        self.receipt_approved();result=self.warehouse_submit(INSPECT,self.warehouse_target(INSPECT)[0]);self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk)
        SecureReturnReceipt.objects.update(serial_numbers=['CHANGED'])
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.assertFalse(SecureReturnInspection.objects.exists());self.assertEqual(Return.objects.get().status,'ITEM_RECEIVED')

    def test_receipt_rejection_and_audit_failure_do_not_advance(self):
        from .models import SecureReturnReceipt
        from .return_approvals import RECEIVE
        self.pickup_approved();target=self.warehouse_target(RECEIVE)[0];result=self.warehouse_submit(RECEIVE,target);self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk)
        self.assertEqual(self.decision(self.approver,pk,'reject').status_code,200)
        self.assertEqual(Return.objects.get().status,'APPROVED');self.assertFalse(SecureReturnReceipt.objects.exists())
        result=self.warehouse_submit(RECEIVE,self.warehouse_target(RECEIVE)[0]);self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk)
        with patch('crm.return_approvals.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(self.approver,pk,'approve')
        self.assertFalse(SecureReturnReceipt.objects.exists());self.assertEqual(Return.objects.get().status,'APPROVED')
        self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')

    def test_warehouse_stage_mfa_and_tenant_scope(self):
        from .return_approvals import RECEIVE
        self.pickup_approved();target=self.warehouse_target(RECEIVE)[0]
        payload={'action':RECEIVE,'payload':{'return_id':target['return_id'],'expected_fingerprint':target['fingerprint'],'receipt_reference':'WH-R-001','received_quantity':1,'serial_mode':'NON_SERIALIZED','serial_numbers':[],'physically_received':True},'reason':'Receive'}
        self.assertEqual(self.write(self.maker,self.url,payload,otp=False).status_code,403)
        self.assertEqual(self.write(self.reviewer,self.url,payload).status_code,403)
        other=self.actor('receipt-foreign','OPERATIONS','MAKER',Organization.objects.create(name='Foreign receipt'))
        self.assertEqual(other[1].get(self.url+f'records/?targets=1&action={RECEIVE}').data['results'],[])
        self.assertEqual(self.write(other,self.url,payload).status_code,409)

    def test_mixed_condition_classification_never_releases_saleable_stock(self):
        from .models import SecureReturnInspection
        from .return_approvals import RECEIVE, INSPECT
        result=self.intake(quantity=2);self.assertEqual(result.status_code,201,result.data)
        target=self.warehouse_target(AUTHORIZE)[0]
        result=self.write(self.maker,self.url,{'action':AUTHORIZE,'payload':{'return_id':target['return_id'],'expected_fingerprint':target['fingerprint']},'reason':'Approve full return'})
        self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        result=self.warehouse_submit(RECEIVE,self.warehouse_target(RECEIVE)[0],received_quantity=2,serial_numbers=['Ab-001','Ab-002'])
        self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        target=self.warehouse_target(INSPECT)[0];self.assertEqual(target['serial_numbers'],['Ab-001','Ab-002'])
        result=self.warehouse_submit(INSPECT,target,saleable_quantity=1,damaged_quantity=0,hold_quantity=1)
        self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        inspection=SecureReturnInspection.objects.get();self.assertEqual((inspection.saleable_quantity,inspection.damaged_quantity,inspection.hold_quantity),(1,0,1))
        self.product.refresh_from_db();self.assertEqual(self.product.stock,3)
        self.assertEqual(StockMovement.objects.count(),1)

    disposition_url='/api/crm/approvals/inventory/disposition/'

    def disposition_actor(self, name, stage, org=None):
        user, client, secret=fixtures.FulfillmentTests.actor(self,'disposition-'+name,'OPERATIONS',None,org)
        user.crm_permissions=['inventory']; user.approval_authorities={'inventory':stage} if stage else {}
        user.save(update_fields=['crm_permissions','approval_authorities'])
        return user,client,secret

    def disposition_actors(self):
        self.im=self.disposition_actor('maker','MAKER')
        self.ir=self.disposition_actor('reviewer','REVIEWER')
        self.ia=self.disposition_actor('approver','APPROVER')

    def inspect_for_disposition(self, saleable=1, damaged=0, hold=1, preferred_resolution="REFUND"):
        from .return_approvals import RECEIVE, INSPECT
        qty=saleable+damaged+hold
        r=self.intake(quantity=qty,preferred_resolution=preferred_resolution);self.assertEqual(r.status_code,201,r.data)
        t=self.warehouse_target(AUTHORIZE)[0]
        r=self.write(self.maker,self.url,{'action':AUTHORIZE,'payload':{'return_id':t['return_id'],'expected_fingerprint':t['fingerprint']},'reason':'Approve return'})
        self.assertEqual(r.status_code,201,r.data);pk=r.data['id'];self.verify(pk)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        r=self.warehouse_submit(RECEIVE,self.warehouse_target(RECEIVE)[0],received_quantity=qty,serial_numbers=[f'SN-D-{i}' for i in range(qty)])
        self.assertEqual(r.status_code,201,r.data);pk=r.data['id'];self.verify(pk)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        r=self.warehouse_submit(INSPECT,self.warehouse_target(INSPECT)[0],saleable_quantity=saleable,damaged_quantity=damaged,hold_quantity=hold)
        self.assertEqual(r.status_code,201,r.data);pk=r.data['id'];self.verify(pk)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)

    def disposition_targets(self, actor=None):
        r=(actor or self.im)[1].get(self.disposition_url+'records/?targets=1')
        self.assertEqual(r.status_code,200,r.data);return r.data['results']

    def disposition_submit(self, target, actor=None, **changes):
        from .return_disposition import ACTION
        payload={'return_id':target['return_id'],'expected_fingerprint':target['fingerprint'],'disposition_reference':'BIN-D-001','segregation_confirmed':True,**changes}
        return self.write(actor or self.im,self.disposition_url,{'action':ACTION,'payload':payload,'reason':'Physical bin allocation checked'})

    def disposition_decide(self, actor, pk, decision, **kw):
        return self.write(actor,f'{self.disposition_url}{pk}/decision/',{'decision':decision,'note':'Verified bin evidence'},**kw)

    def disposition_proposal(self, **counts):
        self.disposition_actors();self.inspect_for_disposition(**counts)
        r=self.disposition_submit(self.disposition_targets()[0]);self.assertEqual(r.status_code,201,r.data)
        return r.data['id']

    def test_disposition_release_only_saleable_and_idempotent_replay(self):
        import uuid
        from .models import SecureReturnDisposition, RazorpayRefund
        pk=self.disposition_proposal();before=Order.objects.get().crm_data
        self.assertEqual(self.ia[1].get(self.disposition_url).data['count'],0)
        r=self.disposition_decide(self.ir,pk,'verify');self.assertEqual(r.status_code,200,r.data)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,3)
        key=uuid.uuid4();r=self.disposition_decide(self.ia,pk,'approve',key=key);self.assertEqual(r.status_code,200,r.data)
        replay=self.disposition_decide(self.ia,pk,'approve',key=key,otp=False);self.assertEqual(replay.status_code,200,replay.data)
        self.assertEqual(replay['Idempotency-Replayed'],'true')
        d=SecureReturnDisposition.objects.get();self.assertEqual((d.saleable_quantity,d.damaged_quantity,d.hold_quantity),(1,0,1))
        self.assertEqual(d.stock_movement.quantity_delta,1);self.assertEqual(d.stock_movement.movement_type,'RETURN')
        self.product.refresh_from_db();self.order.refresh_from_db();self.allocation.refresh_from_db()
        self.assertEqual((self.product.stock,self.order.status,self.order.crm_data,self.allocation.state),(4,'DELIVERED',before,'COMMITTED'))
        self.assertEqual(Return.objects.get().status,'INSPECTED');self.assertFalse(RazorpayRefund.objects.exists())
        self.assertEqual(self.disposition_targets(),[])
        self.assertTrue(self.maker[1].get(self.url+'records/').data['results'][0]['disposition_completed'])
        self.assertNotIn('disposition_reference',self.client.get(self.customer_url).data['requests'][0])
        self.assertEqual(self.im[1].get(self.disposition_url+'records/').data['totals'],{'saleable':1,'damaged':0,'hold':1})
        self.assertEqual(StockMovement.objects.filter(movement_type='RETURN').count(),1)

    def test_disposition_damaged_only_no_saleable_movement(self):
        from .models import SecureReturnDisposition
        pk=self.disposition_proposal(saleable=0,damaged=1,hold=0)
        self.assertEqual(self.disposition_decide(self.ir,pk,'verify').status_code,200)
        self.assertEqual(self.disposition_decide(self.ia,pk,'approve').status_code,200)
        d=SecureReturnDisposition.objects.get();self.assertEqual(d.damaged_quantity,1);self.assertIsNone(d.stock_movement_id)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,3)
        self.assertFalse(StockMovement.objects.filter(movement_type='RETURN').exists())

    def test_disposition_stale_stock_blocks_final_approval(self):
        from .models import Product, SecureReturnDisposition
        pk=self.disposition_proposal();self.assertEqual(self.disposition_decide(self.ir,pk,'verify').status_code,200)
        Product.objects.filter(pk=self.product.pk).update(stock=4)
        self.assertEqual(self.disposition_decide(self.ia,pk,'approve').status_code,409)
        self.assertFalse(SecureReturnDisposition.objects.exists());self.assertFalse(StockMovement.objects.filter(movement_type='RETURN').exists())

    def test_disposition_requires_matching_applied_inspection(self):
        from .models import SecureReturnInspection
        self.disposition_actors();self.inspect_for_disposition()
        target=self.disposition_targets()[0]
        SecureReturnInspection.objects.update(saleable_quantity=2,hold_quantity=0)
        self.assertEqual(self.disposition_targets(),[])
        self.assertEqual(self.disposition_submit(target).status_code,409)

    def test_disposition_strict_payload_mfa_authority_and_duplicate(self):
        from .return_disposition import ACTION
        self.disposition_actors();self.inspect_for_disposition();target=self.disposition_targets()[0]
        self.assertEqual(self.disposition_submit(target,saleable_quantity=2).status_code,400)
        self.assertEqual(self.disposition_submit(target,segregation_confirmed=False).status_code,400)
        payload={'action':ACTION,'payload':{'return_id':target['return_id'],'expected_fingerprint':target['fingerprint'],'disposition_reference':'BIN-D-001','segregation_confirmed':True},'reason':'Checked'}
        self.assertEqual(self.write(self.im,self.disposition_url,payload,otp=False).status_code,403)
        self.assertEqual(self.write(self.maker,self.disposition_url,payload).status_code,403)
        self.assertEqual(self.disposition_submit(target).status_code,201)
        self.assertEqual(self.disposition_submit(target,disposition_reference='BIN-D-002').status_code,409)
        foreign=self.disposition_actor('foreign','MAKER',Organization.objects.create(name='Disposition foreign'))
        self.assertEqual(self.disposition_targets(foreign),[])
        self.assertEqual(self.disposition_submit(target,actor=foreign).status_code,409)
        self.assertEqual(foreign[1].get(self.disposition_url+'records/').data['totals'],{'saleable':0,'damaged':0,'hold':0})

    def test_disposition_audit_rollback_and_rejection(self):
        from .models import SecureReturnDisposition
        pk=self.disposition_proposal();self.assertEqual(self.disposition_decide(self.ir,pk,'verify').status_code,200)
        with patch('crm.return_disposition.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.disposition_decide(self.ia,pk,'approve')
        self.product.refresh_from_db();self.assertEqual(self.product.stock,3)
        self.assertFalse(SecureReturnDisposition.objects.exists());self.assertFalse(StockMovement.objects.filter(movement_type='RETURN').exists())
        self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')
        self.assertEqual(self.disposition_decide(self.ia,pk,'reject').status_code,200)
        self.assertFalse(SecureReturnDisposition.objects.exists());self.assertEqual(len(self.disposition_targets()),1)

    def test_disposition_shares_existing_inventory_hourly_budget(self):
        self.disposition_actors();self.inspect_for_disposition();target=self.disposition_targets()[0]
        # All inspected units count, not only the saleable delta.
        with patch('crm.inventory_approvals.HOURLY_UNITS',1):
            self.assertEqual(self.disposition_submit(target).status_code,409)
        self.assertEqual(self.disposition_submit(target).status_code,201)
        self.product.refresh_from_db()
        payload={'action':'ADJUST_STOCK','payload':{'product_id':self.product.pk,'expected_updated_at':self.product.updated_at.isoformat(),'expected_stock':self.product.stock,'direction':'ADD','quantity':1,'movement_type':'RESTOCK'},'reason':'Manual inventory'}
        with patch('crm.inventory_approvals.HOURLY_UNITS',2):
            self.assertEqual(self.write(self.im,'/api/crm/approvals/inventory/',payload).status_code,409)


    def replacement_ready(self, preferred='REPLACEMENT', hold=0):
        # settings override is also applied to calling tests; keep helper focused on real approval APIs.
        pk=self.disposition_proposal(saleable=1,damaged=1-hold,hold=hold,preferred_resolution=preferred)
        self.assertEqual(self.disposition_decide(self.ir,pk,'verify').status_code,200)
        self.assertEqual(self.disposition_decide(self.ia,pk,'approve').status_code,200)
        return self.warehouse_target('AUTHORIZE_REPLACEMENT')

    def replacement_submit(self, target, **fields):
        return self.write(self.maker,self.url,{'action':'AUTHORIZE_REPLACEMENT','payload':{'return_id':target['return_id'],
            'expected_fingerprint':target['fingerprint'],'address_confirmed':True,**fields},'reason':'Customer confirmed address; same SKU replacement'})

    @override_settings(REPLACEMENT_APPROVAL_REQUIRED=True)
    def test_replacement_allocates_once_and_links_no_charge_order(self):
        import uuid
        from .models import SecureReplacement, RazorpayRefund
        from .order_fulfillment_approvals import _snapshot, _cancellation_snapshot
        from .business_approvals import ApprovalConflict
        t=self.replacement_ready()[0];r=self.replacement_submit(t);self.assertEqual(r.status_code,201,r.data);pk=r.data['id'];self.verify(pk)
        self.product.refresh_from_db();self.assertEqual(self.product.stock,4);self.assertEqual(Order.objects.count(),1)
        key=uuid.uuid4();r=self.decision(self.approver,pk,'approve',key=key);self.assertEqual(r.status_code,200,r.data)
        self.assertEqual(self.decision(self.approver,pk,'approve',key=key,otp=False).status_code,200)
        rep=SecureReplacement.objects.get();self.product.refresh_from_db();self.order.refresh_from_db()
        self.assertEqual((self.product.stock,rep.order.amount,rep.order.status,self.order.status),(2,0,'CONFIRMED','DELIVERED'))
        self.assertEqual(rep.order.source_user_id,self.order.source_user_id);self.assertEqual(rep.order.customer_id,self.order.customer_id)
        self.assertEqual(rep.order.checkout_allocation.state,'COMMITTED');self.assertEqual(rep.stock_movement.quantity_delta,-2)
        self.assertEqual(Return.objects.get().status,'REPLACEMENT_PENDING');self.assertFalse(RazorpayRefund.objects.exists())
        self.assertEqual(self.warehouse_target('AUTHORIZE_REPLACEMENT'),[])
        self.assertEqual(self.client.get(self.customer_url).data['requests'][0]['replacement_order_number'],rep.order.order_number)
        _, evidence=_snapshot(self.org.pk,rep.order_id);self.assertEqual(evidence['payment'],'Approved replacement — no payment due')
        with self.assertRaises(ApprovalConflict):_cancellation_snapshot(self.org.pk,rep.order_id)
        with self.assertRaises(ApprovalConflict):_cancellation_snapshot(self.org.pk,rep.order_id,paid=True)

    @override_settings(REPLACEMENT_APPROVAL_REQUIRED=True)
    def test_replacement_rejects_refund_preference_and_hold(self):
        self.assertEqual(self.replacement_ready(preferred='REFUND'),[])

    @override_settings(REPLACEMENT_APPROVAL_REQUIRED=True)
    def test_replacement_quarantine_requires_review(self):
        self.assertEqual(self.replacement_ready(hold=1),[])

    @override_settings(REPLACEMENT_APPROVAL_REQUIRED=True)
    def test_replacement_stale_stock_and_address_attestation(self):
        t=self.replacement_ready()[0]
        self.assertEqual(self.replacement_submit(t,address_confirmed=False).status_code,400)
        self.assertEqual(self.replacement_submit(t,quantity=100).status_code,400)
        r=self.replacement_submit(t);self.assertEqual(r.status_code,201,r.data);pk=r.data['id'];self.verify(pk)
        type(self.product).objects.filter(pk=self.product.pk).update(stock=1)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.assertEqual(Order.objects.count(),1)

    @override_settings(REPLACEMENT_APPROVAL_REQUIRED=True)
    def test_replacement_audit_rollback(self):
        from .models import SecureReplacement
        t=self.replacement_ready()[0];r=self.replacement_submit(t);self.assertEqual(r.status_code,201,r.data);pk=r.data['id'];self.verify(pk)
        with patch('crm.replacement_approvals.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(self.approver,pk,'approve')
        self.product.refresh_from_db();self.assertEqual(self.product.stock,4);self.assertEqual(Order.objects.count(),1)
        self.assertFalse(SecureReplacement.objects.exists());self.assertEqual(Return.objects.get().status,'INSPECTED')

    @override_settings(REPLACEMENT_APPROVAL_REQUIRED=True)
    def test_replacement_secure_shipping_and_delivery_close_return_without_cod(self):
        from .models import SecureReplacement
        from .order_fulfillment_approvals import ACTION as FULFILL, _snapshot as order_snapshot
        from .shipment_approvals import PACK, DISPATCH, OUT_FOR_DELIVERY, DELIVER, _snapshot as shipment_snapshot
        from .test_shipment_approvals import ShipmentApprovalTests
        t=self.replacement_ready()[0]; r=self.replacement_submit(t);self.assertEqual(r.status_code,201,r.data)
        pk=r.data['id'];self.verify(pk);self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        rep=SecureReplacement.objects.get(); oid=rep.order_id
        def actors(module):
            return [ShipmentApprovalTests.actor(self,f'rep-{module}-{stage}',role,stage,module=module) for role,stage in [('OPERATIONS','MAKER'),('SUPPORT','REVIEWER'),('FINANCE','APPROVER')]]
        def approve(module, people, action, evidence, **extras):
            path=f'/api/crm/approvals/{module}/'; payload={'order_id':oid,'expected_updated_at':evidence['expected_updated_at'],'expected_fingerprint':evidence['fingerprint'],**extras}
            result=self.write(people[0],path,{'action':action,'payload':payload,'reason':'Checked replacement evidence'});self.assertEqual(result.status_code,201,result.data)
            for actor,decision in zip(people[1:],('verify','approve')):
                response=self.write(actor,f'{path}{result.data["id"]}/decision/',{'decision':decision,'note':'Verified'});self.assertEqual(response.status_code,200,response.data)
        approve('orders',actors('orders'),FULFILL,order_snapshot(self.org.pk,oid)[1])
        people=actors('shipments')
        for action,fields in [(PACK,dict(carrier='Test courier',tracking_number='AWB-REPLACE',packing_reference='PACK-REPLACE')),(DISPATCH,dict(handover_reference='HANDOVER-R')),(OUT_FOR_DELIVERY,dict(delivery_reference='OUT-R')),(DELIVER,dict(delivery_reference='POD-R2'))]:
            evidence=shipment_snapshot(self.org.pk,oid,action=action)[2]
            if action==DELIVER:self.assertFalse(evidence['cod_collection_required'])
            approve('shipments',people,action,evidence,**fields)
        rep.order.refresh_from_db(); self.product.refresh_from_db()
        self.assertEqual((rep.order.status,Return.objects.get().status,self.product.stock),('DELIVERED','CLOSED',2))
        self.assertEqual(rep.order.amount,0);self.assertNotIn('codCollectionApprovalId',rep.order.crm_data)

    def returned_refund_ready(self, preferred='REFUND', hold=0):
        from .models import RazorpayAttempt
        scope=override_settings(DEBUG=True, RAZORPAY_TEST_ENABLED=True, RAZORPAY_REFUND_ENABLED=True,
            RETURN_REFUND_APPROVAL_REQUIRED=True, RAZORPAY_KEY_ID='rzp_test_fixture', RAZORPAY_KEY_SECRET='fixture-only')
        scope.enable(); self.addCleanup(scope.disable)
        # Original delivered order, with a verified test capture fixture.
        self.order.crm_data={**self.order.crm_data,'paymentMethod':'UPI','paymentStatus':'Paid — Razorpay Test Mode',
            'paymentProvider':'Razorpay','paymentTestMode':True}
        self.order.save(update_fields=['crm_data','updated_at'])
        self.attempt=RazorpayAttempt.objects.create(allocation=self.allocation,receipt='returned-refund-fixture',key_id='rzp_test_fixture',amount=200000,
            gateway_order_id='order_returnfixture',gateway_payment_id='pay_returnfixture',state='PAID')
        pk=self.disposition_proposal(saleable=0,damaged=1-hold,hold=hold,preferred_resolution=preferred)
        self.assertEqual(self.disposition_decide(self.ir,pk,'verify').status_code,200)
        self.assertEqual(self.disposition_decide(self.ia,pk,'approve').status_code,200)
        return self.warehouse_target('AUTHORIZE_RETURN_REFUND')

    def returned_refund_submit(self,target,**changes):
        return self.write(self.maker,self.url,{'action':'AUTHORIZE_RETURN_REFUND','payload':{'return_id':target['return_id'],
            'expected_fingerprint':target['fingerprint'],**changes},'reason':'Refund inspected returned item'})

    def returned_refund_authorized(self):
        from .models import RazorpayRefund
        t=self.returned_refund_ready()[0];self.assertEqual(t['refund_amount_paise'],100000)
        response=self.returned_refund_submit(t);self.assertEqual(response.status_code,201,response.data);pk=response.data['id'];self.verify(pk)
        response=self.decision(self.approver,pk,'approve');self.assertEqual(response.status_code,200,response.data)
        return RazorpayRefund.objects.get(approval_id=pk)

    def return_refund_remote(self,row,status='processed'):
        return {'id':'rfnd_returnfixture','payment_id':self.attempt.gateway_payment_id,'amount':row.amount,'currency':'INR','receipt':row.receipt,'status':status}

    def return_payment_remote(self,refunded=False):
        return {'id':self.attempt.gateway_payment_id,'order_id':self.attempt.gateway_order_id,'amount':self.attempt.amount,
            'currency':'INR','captured':True,'status':'captured','amount_refunded':100000 if refunded else 0,'refund_status':'partial' if refunded else None}

    def test_return_refund_calculation_discount_and_shipping(self):
        from .returned_refunds import calculate_amount
        from .business_approvals import ApprovalConflict
        data={'items':[{'id':1,'price':100,'mrp':120,'quantity':2},{'id':2,'price':200,'mrp':200,'quantity':1}],
            'subtotal':440,'discount':40,'couponDiscount':30,'delivery':99,'total':469}
        self.assertEqual(calculate_amount(data,46900,1,1)['refund_amount_paise'],9250)
        with self.assertRaises(ApprovalConflict):calculate_amount(data,46900,1,3)
        with self.assertRaises(ApprovalConflict):calculate_amount({**data,'total':470},46900,1,1)
        with self.assertRaises(ApprovalConflict):calculate_amount({**data,'couponDiscount':500},46900,1,1)

    def test_return_refund_partial_processed_closes_only_return(self):
        from .razorpay_refunds import process_refund
        with patch('crm.razorpay_service.gateway') as remote:
            row=self.returned_refund_authorized();remote.assert_not_called()
        self.assertEqual(Return.objects.get().status,'REFUND_PENDING')
        self.assertEqual(row.state,'QUEUED');self.assertEqual(row.amount,100000)
        remote=self.return_refund_remote(row)
        with patch('crm.razorpay_service.gateway',side_effect=[self.return_payment_remote(),remote,remote,self.return_payment_remote(True)]) as calls:
            self.assertTrue(process_refund(row.pk));self.assertFalse(process_refund(row.pk));self.assertEqual(calls.call_count,4)
            self.assertEqual(calls.call_args_list[1].args[2]['amount'],100000)
        row.refresh_from_db();self.order.refresh_from_db();self.product.refresh_from_db();self.allocation.refresh_from_db()
        self.assertEqual((row.state,Return.objects.get().status,self.order.status,self.product.stock,self.allocation.state),('PROCESSED','CLOSED','DELIVERED',3,'COMMITTED'))
        self.assertEqual(self.client.get(self.customer_url).data['requests'][0]['return_refund_state'],'PROCESSED')
        self.assertEqual(self.warehouse_target('AUTHORIZE_RETURN_REFUND'),[])

    def test_return_refund_timeout_never_posts_twice(self):
        from .models import RazorpayRefund
        from .razorpay_refunds import process_refund
        from .checkout_service import CheckoutUnavailable
        row=self.returned_refund_authorized();remote=self.return_refund_remote(row)
        with patch('crm.razorpay_service.gateway',side_effect=[self.return_payment_remote(),CheckoutUnavailable()]):
            self.assertFalse(process_refund(row.pk))
        row.refresh_from_db();self.assertEqual(row.state,'CREATING');self.assertEqual(Return.objects.get().status,'REFUND_PENDING')
        RazorpayRefund.objects.filter(pk=row.pk).update(next_attempt_at=timezone.now())
        with patch('crm.razorpay_service.gateway',side_effect=[{'count':1,'items':[remote]},remote,self.return_payment_remote(True)]) as calls:
            self.assertTrue(process_refund(row.pk));self.assertTrue(all(c.args[0]=='GET' for c in calls.call_args_list))

    def test_return_refund_wrong_amount_fails_closed(self):
        from .razorpay_refunds import process_refund
        row=self.returned_refund_authorized()
        with patch('crm.razorpay_service.gateway',side_effect=[self.return_payment_remote(),{**self.return_refund_remote(row),'amount':1}]):
            self.assertFalse(process_refund(row.pk))
        row.refresh_from_db();self.assertEqual(row.state,'REVIEW');self.assertEqual(Return.objects.get().status,'REFUND_PENDING')
        self.product.refresh_from_db();self.assertEqual(self.product.stock,3)

    def test_return_refund_rejects_client_amount_and_replacement_preference(self):
        t=self.returned_refund_ready()[0]
        self.assertEqual(self.returned_refund_submit(t,amount=1).status_code,400)
        item=SecureReturnItem.objects.get();item.preferred_resolution='REPLACEMENT';item.save(update_fields=['preferred_resolution'])
        self.assertEqual(self.returned_refund_submit(t).status_code,409)

    def test_return_refund_quarantine_not_eligible(self):
        self.assertEqual(self.returned_refund_ready(hold=1),[])

    @override_settings(DEBUG=True, RAZORPAY_TEST_ENABLED=True, RAZORPAY_REFUND_ENABLED=True,
        RETURN_REFUND_APPROVAL_REQUIRED=True, RAZORPAY_KEY_ID='rzp_test_fixture', RAZORPAY_KEY_SECRET='fixture-only')
    def test_return_refund_cod_not_eligible(self):
        pk=self.disposition_proposal(saleable=0,damaged=1,hold=0,preferred_resolution='REFUND')
        self.assertEqual(self.disposition_decide(self.ir,pk,'verify').status_code,200)
        self.assertEqual(self.disposition_decide(self.ia,pk,'approve').status_code,200)
        self.assertEqual(self.warehouse_target('AUTHORIZE_RETURN_REFUND'),[])

    def test_return_refund_preexisting_gateway_refund_prevents_post(self):
        from .razorpay_refunds import process_refund
        row=self.returned_refund_authorized()
        with patch('crm.razorpay_service.gateway',return_value=self.return_payment_remote(True)) as calls:
            self.assertFalse(process_refund(row.pk));self.assertEqual(calls.call_count,1);self.assertEqual(calls.call_args.args[0],'GET')
        row.refresh_from_db();self.assertEqual(row.state,'REVIEW');self.assertEqual(Return.objects.get().status,'REFUND_PENDING')

    def test_return_refund_pending_never_closes_return(self):
        from .razorpay_refunds import process_refund
        row=self.returned_refund_authorized();remote=self.return_refund_remote(row,'pending')
        with patch('crm.razorpay_service.gateway',side_effect=[self.return_payment_remote(),remote,remote]):
            self.assertFalse(process_refund(row.pk))
        row.refresh_from_db();self.assertEqual(row.state,'PENDING');self.assertEqual(Return.objects.get().status,'REFUND_PENDING')

    def test_recovery_default_never_posts_for_legacy_claim(self):
        from .razorpay_refunds import recover_existing
        from .models import RazorpayRefund
        row=self.returned_refund_authorized()
        RazorpayRefund.objects.filter(pk=row.pk).update(state='CREATING',next_attempt_at=timezone.now())
        with patch('crm.razorpay_service.gateway',return_value={'count':0,'items':[]}) as calls:
            self.assertEqual(recover_existing(row.pk),'REMOTE_NOT_FOUND_NO_RETRY')
            self.assertEqual(calls.call_count,1)
            self.assertEqual(calls.call_args.args[0],'GET')
        row.refresh_from_db();self.assertEqual(row.idempotency_key,'')
        self.assertEqual(row.state,'CREATING')

    def test_legacy_retry_requires_confirmation_and_keeps_original_body(self):
        from .razorpay_refunds import recover_existing
        from .models import RazorpayRefund
        from .checkout_service import CheckoutConflict
        row=self.returned_refund_authorized();remote=self.return_refund_remote(row)
        RazorpayRefund.objects.filter(pk=row.pk).update(state='CREATING',next_attempt_at=timezone.now())
        empty={'count':0,'items':[]}
        with patch('crm.razorpay_service.gateway',return_value=empty) as calls:
            with self.assertRaises(CheckoutConflict):recover_existing(row.pk,retry=True)
            self.assertEqual(calls.call_count,1)
        with patch('crm.razorpay_service.gateway',side_effect=[empty,self.return_payment_remote(),remote,remote,self.return_payment_remote(True)]) as calls:
            self.assertEqual(recover_existing(row.pk,retry=True,allow_legacy=True),'PROCESSED')
            post=calls.call_args_list[2]
            self.assertEqual(post.args,('POST',f'payments/{self.attempt.gateway_payment_id}/refund',{'amount':row.amount,'speed':'normal','receipt':row.receipt}))
        row.refresh_from_db();self.assertEqual(post.kwargs['refund_idempotency'],row.idempotency_key)
        self.assertEqual(row.recovery_attempts,1);self.assertEqual(Return.objects.get().status,'CLOSED')

    def test_recovery_reuses_key_after_timeout_and_never_automatically_posts(self):
        from .razorpay_refunds import recover_existing,process_refund
        from .razorpay_service import GatewayUnavailable
        from .models import RazorpayRefund
        row=self.returned_refund_authorized();empty={'count':0,'items':[]}
        with patch('crm.razorpay_service.gateway',side_effect=[self.return_payment_remote(),GatewayUnavailable('NETWORK_TIMEOUT')]) as calls:
            self.assertFalse(process_refund(row.pk));first=calls.call_args_list[1]
        row.refresh_from_db();self.assertEqual(row.last_diagnostic,'NETWORK_TIMEOUT');self.assertTrue(row.idempotency_key)
        RazorpayRefund.objects.filter(pk=row.pk).update(next_attempt_at=timezone.now())
        with patch('crm.razorpay_service.gateway',return_value=empty) as calls:
            self.assertFalse(process_refund(row.pk));self.assertEqual(calls.call_args.args[0],'GET')
        RazorpayRefund.objects.filter(pk=row.pk).update(next_attempt_at=timezone.now())
        with patch('crm.razorpay_service.gateway',side_effect=[empty,self.return_payment_remote(),GatewayUnavailable('HTTP_409')]) as calls:
            self.assertEqual(recover_existing(row.pk,retry=True),'CREATING');second=calls.call_args_list[2]
        self.assertEqual(first,second)
        row.refresh_from_db();self.assertEqual(row.recovery_attempts,1);self.assertEqual(row.last_diagnostic,'HTTP_409')

    def test_signed_refund_event_requires_authenticated_evidence_and_is_idempotent(self):
        import hashlib,hmac,json
        from .models import RazorpayRefund,RazorpayWebhookReceipt
        from .razorpay_reconciliation import process_receipt
        row=self.returned_refund_authorized();remote=self.return_refund_remote(row)
        RazorpayRefund.objects.filter(pk=row.pk).update(state='CREATING')
        secret='independent-test-webhook-secret-123456789'
        body=json.dumps({'event':'refund.processed','payload':{'refund':{'entity':{**remote,'amount':1}}}}).encode()
        signature=hmac.new(secret.encode(),body,hashlib.sha256).hexdigest()
        with override_settings(RAZORPAY_WEBHOOK_ENABLED=True,RAZORPAY_WEBHOOK_SECRET=secret):
            with patch('crm.razorpay_service.gateway') as calls:
                for event_id in ('evt_refund','evt_replay'):
                    result=APIClient(enforce_csrf_checks=True).post('/api/payments/razorpay/webhook/',body,content_type='application/json',HTTP_X_RAZORPAY_SIGNATURE=signature,HTTP_X_RAZORPAY_EVENT_ID=event_id)
                    self.assertEqual(result.status_code,200)
                calls.assert_not_called()
            event=RazorpayWebhookReceipt.objects.get();self.assertEqual(event.gateway_refund_id,remote['id'])
            with patch('crm.razorpay_service.gateway',side_effect=[{'count':1,'items':[remote]},remote,self.return_payment_remote(True)]) as calls:
                self.assertTrue(process_receipt(event.pk));self.assertFalse(process_receipt(event.pk))
                self.assertTrue(all(c.args[0]=='GET' for c in calls.call_args_list))
        row.refresh_from_db();self.assertEqual(row.state,'PROCESSED');self.assertEqual(Return.objects.get().status,'CLOSED')

    def test_refund_webhook_cannot_create_queued_refund(self):
        from .models import RazorpayWebhookReceipt
        from .razorpay_reconciliation import process_receipt
        row=self.returned_refund_authorized()
        event=RazorpayWebhookReceipt.objects.create(event_id='evt_queued',body_digest='1'*64,key_id=row.attempt.key_id,event_type='refund.created',gateway_payment_id=row.attempt.gateway_payment_id,gateway_refund_id='rfnd_fixture',gateway_order_id='')
        with patch('crm.razorpay_service.gateway') as calls:
            self.assertFalse(process_receipt(event.pk));calls.assert_not_called()
        row.refresh_from_db();self.assertEqual(row.state,'QUEUED')
