"""Local PostgreSQL shipment authorization tests; no real courier or payment calls."""
import uuid
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from accounts.models import Organization
from . import test_order_fulfillment_approvals as fixtures
from .test_checkout_allocation import CheckoutFixtures
from .models import Order, OrderShipment, CheckoutAllocation as Allocation, BusinessApprovalRequest as Approval, StockMovement, OrderActivityEvent
from .order_fulfillment_approvals import _snapshot, ACTION
from .shipment_approvals import PACK, DISPATCH, OUT_FOR_DELIVERY, DELIVER, EXCEPTION


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL checkout locks')
@override_settings(DELIVERY_APPROVAL_REQUIRED=False, SHIPMENT_APPROVAL_REQUIRED=True, ORDER_FULFILLMENT_APPROVAL_REQUIRED=True, SECURE_CHECKOUT_ENABLED=True,
    PRODUCT_CREATE_APPROVAL_REQUIRED=True, COUPON_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False,
    RAZORPAY_TEST_ENABLED=False, RAZORPAY_WEBHOOK_ENABLED=False, CHECKOUT_RESERVATION_TEST_MODE=False, STAFF_TOTP_REQUIRED=True)
class ShipmentApprovalTests(CheckoutFixtures, APITestCase):
    url = '/api/crm/approvals/shipments/'
    write = fixtures.FulfillmentTests.write
    decision = fixtures.FulfillmentTests.decision

    def actor(self, name, role, stage, org=None, module='shipments'):
        # Reuse the verified JWT fixture, with a shipment-only grant for the new workflow.
        user, client, secret = fixtures.FulfillmentTests.actor(self, name, role, None, org)
        user.crm_permissions = [module]
        user.approval_authorities = {module: stage} if stage else {}
        user.save(update_fields=['crm_permissions', 'approval_authorities'])
        return user, client, secret

    def setUp(self):
        super().setUp()
        result = self.send(); self.assertEqual(result.status_code, 201, result.data)
        self.order = Order.objects.get()
        # Establish fulfillment via the real previous approval API, not a status edit.
        fm = self.actor('fulfill-maker', 'OPERATIONS', 'MAKER', module='orders')
        fr = self.actor('fulfill-reviewer', 'SUPPORT', 'REVIEWER', module='orders')
        fa = self.actor('fulfill-approver', 'FINANCE', 'APPROVER', module='orders')
        path = '/api/crm/approvals/orders/'
        _, data = _snapshot(self.org.pk, self.order.pk)
        response = self.write(fm, path, {'action': ACTION, 'payload': {'order_id': self.order.pk,
            'expected_updated_at': data['expected_updated_at'], 'expected_fingerprint': data['fingerprint']}, 'reason': 'Prepare order'})
        self.assertEqual(response.status_code, 201, response.data)
        self.fulfillment_id = response.data['id']
        for actor, action in ((fr,'verify'),(fa,'approve')):
            response = self.write(actor, f'{path}{self.fulfillment_id}/decision/', {'decision':action, 'note':'Checked order'})
            self.assertEqual(response.status_code, 200, response.data)
        self.maker = self.actor('packing-maker','OPERATIONS','MAKER')
        self.reviewer = self.actor('packing-reviewer','SUPPORT','REVIEWER')
        self.approver = self.actor('packing-approver','FINANCE','APPROVER')
        self.order.refresh_from_db()
        self.target = self.targets()[0]

    def targets(self, actor=None):
        result = (actor or self.maker)[1].get(self.url+'targets/')
        self.assertEqual(result.status_code,200,result.data)
        return result.data['results']

    def payload(self, target=None, **changes):
        t = target or self.target
        data = {'order_id':t['order_id'], 'expected_updated_at':t['expected_updated_at'], 'expected_fingerprint':t['fingerprint']}
        if t['action'] == PACK:
            data.update(carrier='Test courier',tracking_number='AWB-123',packing_reference='PACK-001')
        else:
            data['handover_reference']='MANIFEST-001'
        return {**data,**changes}

    def submit(self, actor=None, target=None, payload=None, action=None, **kw):
        t = target or self.target
        return self.write(actor or self.maker, self.url, {'action':action or t['action'], 'payload':self.payload(t) if payload is None else payload, 'reason':'Checked physical evidence'}, **kw)

    def proposal(self, **kw):
        response=self.submit(**kw);self.assertEqual(response.status_code,201,response.data);return response.data['id']

    def verify(self, pk, actor=None):
        response=self.decision(actor or self.reviewer,pk,'verify');self.assertEqual(response.status_code,200,response.data)

    def packed(self):
        pk=self.proposal(); self.verify(pk)
        response=self.decision(self.approver,pk,'approve'); self.assertEqual(response.status_code,200,response.data)
        return OrderShipment.objects.get()

    def dispatch_actors(self):
        return (self.actor('dispatch-maker','OPERATIONS','MAKER'),self.actor('dispatch-reviewer','SUPPORT','REVIEWER'),self.actor('dispatch-approver','FINANCE','APPROVER'))

    def test_packing_then_independent_dispatch_and_idempotent_replay(self):
        pk=self.proposal();self.verify(pk); self.assertFalse(OrderShipment.objects.exists())
        response=self.decision(self.approver,pk,'approve');self.assertEqual(response.status_code,200,response.data)
        shipment=OrderShipment.objects.get();self.order.refresh_from_db()
        self.assertEqual((shipment.status,self.order.status),('PREPARING','PROCESSING'))
        self.assertIsNone(shipment.shipped_at)
        dm,dr,da=self.dispatch_actors();target=self.targets(dm)[0]
        self.assertEqual((target['action'],target['packing_approval_id']),(DISPATCH,pk))
        dp=self.proposal(actor=dm,target=target);self.verify(dp,dr)
        key=uuid.uuid4();response=self.decision(da,dp,'approve',key=key);self.assertEqual(response.status_code,200,response.data)
        replay=self.decision(da,dp,'approve',key=key,otp=False);self.assertEqual(replay.status_code,200,replay.data)
        shipment.refresh_from_db();self.order.refresh_from_db();self.product.refresh_from_db()
        self.assertEqual((shipment.status,self.order.status,self.product.stock),('IN_TRANSIT','SHIPPED',3));self.assertIsNotNone(shipment.shipped_at)
        self.assertEqual(OrderShipment.objects.count(),1);self.assertEqual(StockMovement.objects.count(),1)
        self.assertEqual(Allocation.objects.get().state,'COMMITTED');self.assertEqual(self.order.crm_data['paymentStatus'],'Pay on delivery')
        self.assertEqual(OrderActivityEvent.objects.filter(order=self.order,event_type='SHIPMENT').count(),2)

    def test_fulfillment_receipt_required(self):
        Approval.objects.filter(pk=self.fulfillment_id).update(status='REJECTED')
        self.assertEqual(self.targets(),[]);self.assertEqual(self.submit().status_code,409)

    def test_dispatch_before_packing_and_invalid_fields_are_blocked(self):
        self.assertEqual(self.submit(action=DISPATCH).status_code,400)
        self.assertEqual(self.submit(action=DISPATCH,payload={k:v for k,v in self.payload().items() if k in ('order_id','expected_updated_at','expected_fingerprint')}|{'handover_reference':'X'}).status_code,409)
        self.assertEqual(self.submit(payload=self.payload(status='SHIPPED')).status_code,400)
        self.assertEqual(self.submit(payload=self.payload(tracking_number='javascript:foo')).status_code,400)

    def test_tenant_authority_and_fresh_mfa(self):
        self.assertEqual(self.submit(otp=False).status_code,403);self.assertEqual(self.submit(actor=self.reviewer).status_code,403)
        foreign=self.actor('foreign','OPERATIONS','MAKER',Organization.objects.create(name='Other shipment tenant'))
        self.assertEqual(self.targets(foreign),[]);self.assertEqual(self.submit(actor=foreign).status_code,409)
        reader=self.actor('reader','OPERATIONS',None)
        self.assertEqual(reader[1].get(self.url).status_code,403)
        self.assertEqual(reader[1].get(self.url+'capabilities/').data,{'enabled':True,'stage':None})

    def test_stale_snapshot_and_duplicate_proposal(self):
        pk=self.proposal(); second=self.actor('second','OPERATIONS','MAKER')
        self.assertEqual(self.submit(actor=second).status_code,409);self.verify(pk)
        details={**self.order.crm_data,'address':{**self.order.crm_data['address'],'line':'Changed'}}
        Order.objects.filter(pk=self.order.pk).update(crm_data=details)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409);self.assertFalse(OrderShipment.objects.exists())

    def test_packing_rejection_does_not_create_shipment(self):
        pk=self.proposal();self.verify(pk);result=self.decision(self.approver,pk,'reject')
        self.assertEqual(result.status_code,200,result.data);self.assertFalse(OrderShipment.objects.exists())
        self.order.refresh_from_db();self.assertEqual(self.order.status,'PROCESSING')

    def test_direct_write_blocked_and_dispatch_stale_after_shipment_edit(self):
        self.assertEqual(self.maker[1].post('/api/crm/shipments/',{'order':self.order.pk,'carrier':'Test','tracking_number':'AWB-OTHER'},format='json').status_code,409)
        shipment=self.packed();dm,dr,da=self.dispatch_actors();target=self.targets(dm)[0]
        self.assertEqual(dm[1].patch(f'/api/crm/shipments/{shipment.pk}/',{'status':'IN_TRANSIT'},format='json').status_code,409)
        pk=self.proposal(actor=dm,target=target);self.verify(pk,dr)
        OrderShipment.objects.filter(pk=shipment.pk).update(tracking_number='CHANGED')
        self.assertEqual(self.decision(da,pk,'approve').status_code,409);self.order.refresh_from_db();self.assertEqual(self.order.status,'PROCESSING')

    def test_audit_failure_rolls_back_packing(self):
        pk=self.proposal();self.verify(pk)
        with patch('crm.shipment_approvals.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(self.approver,pk,'approve')
        self.assertFalse(OrderShipment.objects.exists());self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')

    def test_disabled_policy_is_read_only_for_secure_orders(self):
        with override_settings(SHIPMENT_APPROVAL_REQUIRED=False):
            self.assertEqual(self.maker[1].get(self.url+'capabilities/').data,{'enabled':False,'stage':None})
            self.assertEqual(self.submit().status_code,404)
            self.assertEqual(self.maker[1].post('/api/crm/shipments/',{'order':self.order.pk,'carrier':'Test','tracking_number':'ABC'},format='json').status_code,409)

    def delivery_actors(self, label):
        return (self.actor(label+'-maker','OPERATIONS','MAKER'), self.actor(label+'-reviewer','SUPPORT','REVIEWER'), self.actor(label+'-approver','FINANCE','APPROVER'))

    def dispatched(self):
        shipment=self.packed(); maker, reviewer, approver=self.dispatch_actors()
        target=self.targets(maker)[0]; pk=self.proposal(actor=maker,target=target);self.verify(pk,reviewer)
        response=self.decision(approver,pk,'approve');self.assertEqual(response.status_code,200,response.data)
        shipment.refresh_from_db();return shipment

    def delivery_request(self, action, actors, **fields):
        target=self.targets(actors[0])[0]
        payload={k:v for k,v in self.payload(target).items() if k in ('order_id','expected_updated_at','expected_fingerprint')}
        payload.update(delivery_reference='COURIER-REF',**fields)
        return self.submit(actor=actors[0],target=target,action=action,payload=payload)

    def delivery_apply(self, action, actors, **fields):
        response=self.delivery_request(action,actors,**fields);self.assertEqual(response.status_code,201,response.data)
        pk=response.data['id'];self.verify(pk,actors[1]);response=self.decision(actors[2],pk,'approve')
        self.assertEqual(response.status_code,200,response.data);return pk

    @override_settings(DELIVERY_APPROVAL_REQUIRED=True)
    def test_delivery_lifecycle_cod_evidence_and_customer_projection(self):
        shipment=self.dispatched();actors=self.delivery_actors('out');self.delivery_apply(OUT_FOR_DELIVERY,actors)
        shipment.refresh_from_db();self.order.refresh_from_db();self.assertEqual((shipment.status,self.order.status),('OUT_FOR_DELIVERY','SHIPPED'))
        response=self.client.get('/api/storefront/account/orders/');self.assertEqual(response.status_code,200,response.data)
        self.assertEqual(response.data[0]['shipment']['status'],'OUT_FOR_DELIVERY')
        actors=self.delivery_actors('delivered');result=self.delivery_request(DELIVER,actors,cod_collected_amount='2000.00',cod_collection_reference='COD-001')
        self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk,actors[1]);shipment.refresh_from_db();self.assertIsNone(shipment.delivered_at)
        key=uuid.uuid4();result=self.decision(actors[2],pk,'approve',key=key);self.assertEqual(result.status_code,200,result.data)
        result=self.decision(actors[2],pk,'approve',key=key,otp=False);self.assertEqual(result.status_code,200,result.data)
        shipment.refresh_from_db();self.order.refresh_from_db();self.product.refresh_from_db()
        self.assertEqual((shipment.status,self.order.status,self.product.stock),('DELIVERED','DELIVERED',3));self.assertIsNotNone(shipment.delivered_at)
        self.assertEqual(self.order.crm_data['paymentStatus'],'COD collected — staff attested');self.assertEqual(self.order.crm_data['codCollectionApprovalId'],pk)
        self.assertEqual(Allocation.objects.get().state,'COMMITTED');self.assertEqual(StockMovement.objects.count(),1)
        self.assertEqual(self.targets(actors[0]),[]);self.assertEqual(OrderActivityEvent.objects.filter(order=self.order,event_type='SHIPMENT').count(),4)

    @override_settings(DELIVERY_APPROVAL_REQUIRED=True)
    def test_delivery_exception_retry_never_releases_stock(self):
        shipment=self.dispatched();self.delivery_apply(EXCEPTION,self.delivery_actors('exception'))
        shipment.refresh_from_db();self.order.refresh_from_db();self.product.refresh_from_db()
        self.assertEqual((shipment.status,self.order.status,self.product.stock),('EXCEPTION','SHIPPED',3));self.assertIsNone(shipment.delivered_at)
        self.assertEqual(self.order.crm_data['paymentStatus'],'Pay on delivery');self.assertEqual(Allocation.objects.get().state,'COMMITTED')
        actors=self.delivery_actors('retry');self.assertEqual(self.targets(actors[0])[0]['allowed_actions'],[OUT_FOR_DELIVERY]);self.delivery_apply(OUT_FOR_DELIVERY,actors)
        shipment.refresh_from_db();self.assertEqual(shipment.status,'OUT_FOR_DELIVERY')

    @override_settings(DELIVERY_APPROVAL_REQUIRED=True)
    def test_cannot_skip_out_for_delivery(self):
        self.dispatched();actors=self.delivery_actors('skip')
        result=self.delivery_request(DELIVER,actors,cod_collected_amount='2000.00',cod_collection_reference='COD-002')
        self.assertEqual(result.status_code,409,result.data)

    @override_settings(DELIVERY_APPROVAL_REQUIRED=True)
    def test_cod_collection_missing_or_wrong_amount_blocks_delivery(self):
        self.dispatched();self.delivery_apply(OUT_FOR_DELIVERY,self.delivery_actors('out'))
        for label,fields in [('missing',{}),('wrong',{'cod_collected_amount':'1999.99','cod_collection_reference':'COD-003'})]:
            result=self.delivery_request(DELIVER,self.delivery_actors(label),**fields);self.assertEqual(result.status_code,409,result.data)
        self.order.refresh_from_db();self.assertEqual(self.order.status,'SHIPPED')

    @override_settings(DELIVERY_APPROVAL_REQUIRED=True)
    def test_delivery_reject_and_stale_shipment(self):
        shipment=self.dispatched();actors=self.delivery_actors('reject')
        result=self.delivery_request(OUT_FOR_DELIVERY,actors);self.assertEqual(result.status_code,201,result.data)
        self.verify(result.data['id'],actors[1]);result=self.decision(actors[2],result.data['id'],'reject');self.assertEqual(result.status_code,200,result.data)
        shipment.refresh_from_db();self.assertEqual(shipment.status,'IN_TRANSIT')
        actors=self.delivery_actors('stale');result=self.delivery_request(OUT_FOR_DELIVERY,actors);self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk,actors[1])
        OrderShipment.objects.filter(pk=shipment.pk).update(updated_at=timezone.now()+timedelta(seconds=1))
        self.assertEqual(self.decision(actors[2],pk,'approve').status_code,409)

    @override_settings(DELIVERY_APPROVAL_REQUIRED=True)
    def test_delivery_requires_historical_dispatch_receipt(self):
        self.dispatched();Approval.objects.filter(action=DISPATCH).update(status='REJECTED')
        self.assertEqual(self.targets(self.delivery_actors('missing-dispatch')[0]),[])

    @override_settings(DELIVERY_APPROVAL_REQUIRED=True)
    def test_delivery_audit_failure_rolls_back_status_and_cod(self):
        shipment=self.dispatched();self.delivery_apply(OUT_FOR_DELIVERY,self.delivery_actors('out'));actors=self.delivery_actors('rollback')
        result=self.delivery_request(DELIVER,actors,cod_collected_amount='2000.00',cod_collection_reference='COD-ROLLBACK');self.assertEqual(result.status_code,201,result.data);pk=result.data['id'];self.verify(pk,actors[1])
        with patch('crm.shipment_approvals.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(actors[2],pk,'approve')
        shipment.refresh_from_db();self.order.refresh_from_db();self.assertEqual((shipment.status,self.order.status),('OUT_FOR_DELIVERY','SHIPPED'));self.assertIsNone(shipment.delivered_at)
        self.assertEqual(self.order.crm_data['paymentStatus'],'Pay on delivery')

    def test_pending_cancellation_blocks_packing_and_final_release_prevents_dispatch(self):
        # Start packing, then submit cancellation before any physical packing record.
        pack_id=self.proposal();self.verify(pack_id)
        path='/api/crm/approvals/orders/'
        cm=self.actor('cancel-maker','OPERATIONS','MAKER',module='orders')
        cr=self.actor('cancel-reviewer','SUPPORT','REVIEWER',module='orders')
        ca=self.actor('cancel-approver','FINANCE','APPROVER',module='orders')
        targets=cm[1].get(path+'targets/?action=CANCEL_UNPACKED_COD').data['results'];self.assertEqual(len(targets),1);t=targets[0]
        response=self.write(cm,path,{'action':'CANCEL_UNPACKED_COD','payload':{'order_id':t['order_id'],
            'expected_updated_at':t['expected_updated_at'],'expected_fingerprint':t['fingerprint']},'reason':'Physical stock saleable; cancel before packing'})
        self.assertEqual(response.status_code,201,response.data);pk=response.data['id']
        self.assertEqual(self.targets(),[])
        self.assertEqual(self.decision(self.approver,pack_id,'approve').status_code,409)
        for actor,decision in ((cr,'verify'),(ca,'approve')):
            response=self.write(actor,f'{path}{pk}/decision/',{'decision':decision,'note':'Checked physical goods'})
            self.assertEqual(response.status_code,200,response.data)
        self.order.refresh_from_db();self.product.refresh_from_db()
        self.assertEqual((self.order.status,self.product.stock),('CANCELLED',5))
        self.assertFalse(OrderShipment.objects.exists())

    def packed_cancel_request(self, actor, **changes):
        path = '/api/crm/approvals/orders/'
        targets = actor[1].get(path+'targets/?action=CANCEL_PACKED_COD').data['results']
        self.assertEqual(len(targets), 1, targets)
        t = targets[0]
        payload = {'order_id': t['order_id'], 'expected_updated_at': t['expected_updated_at'],
                   'expected_fingerprint': t['fingerprint'], 'warehouse_reference': 'UNPACK-001',
                   'all_items_saleable': True, **changes}
        return self.write(actor, path, {'action': 'CANCEL_PACKED_COD', 'payload': payload, 'reason': 'Customer cancellation; warehouse inspected'})

    def packed_cancel_actors(self):
        return tuple(self.actor('cancel-'+stage.lower(), role, stage, module='orders')
                     for role, stage in [('OPERATIONS','MAKER'),('SUPPORT','REVIEWER'),('FINANCE','APPROVER')])

    def cancel_decision(self, actor, pk, decision, **kw):
        return self.write(actor, f'/api/crm/approvals/orders/{pk}/decision/', {'decision':decision,'note':'Checked warehouse evidence'}, **kw)

    def test_packed_cod_cancellation_restores_once_and_blocks_dispatch(self):
        shipment = self.packed()
        dm,dr,da = self.dispatch_actors()
        target = self.targets(dm)[0]
        dp = self.proposal(actor=dm,target=target); self.verify(dp,dr)
        cm,cr,ca = self.packed_cancel_actors()
        r = self.packed_cancel_request(cm); self.assertEqual(r.status_code,201,r.data); pk=r.data['id']
        self.assertEqual(self.targets(dm),[])
        self.assertEqual(self.decision(da,dp,'approve').status_code,409)
        self.assertEqual(self.cancel_decision(cr,pk,'verify').status_code,200)
        self.product.refresh_from_db(); self.assertEqual(self.product.stock,3)
        key=uuid.uuid4(); result=self.cancel_decision(ca,pk,'approve',key=key)
        self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(self.cancel_decision(ca,pk,'approve',key=key,otp=False).status_code,200)
        shipment.refresh_from_db(); self.order.refresh_from_db(); self.product.refresh_from_db()
        self.assertEqual((shipment.status,self.order.status,self.product.stock,Allocation.objects.get().state),('CANCELLED','CANCELLED',5,'RELEASED'))
        self.assertEqual(StockMovement.objects.filter(movement_type='CHECKOUT_CANCEL').count(),1)
        self.assertIsNone(shipment.shipped_at)

    def test_packed_cancellation_requires_warehouse_attestation(self):
        self.packed(); cm,_,_=self.packed_cancel_actors()
        r=self.packed_cancel_request(cm,all_items_saleable=False)
        self.assertEqual(r.status_code,400,r.data)
        self.product.refresh_from_db(); self.assertEqual(self.product.stock,3)

    def test_packed_cancellation_rejection_leaves_stock_held(self):
        shipment=self.packed(); cm,cr,ca=self.packed_cancel_actors()
        r=self.packed_cancel_request(cm); self.assertEqual(r.status_code,201,r.data); pk=r.data['id']
        self.assertEqual(self.cancel_decision(cr,pk,'verify').status_code,200)
        self.assertEqual(self.cancel_decision(ca,pk,'reject').status_code,200)
        self.product.refresh_from_db(); shipment.refresh_from_db()
        self.assertEqual((self.product.stock,shipment.status,Allocation.objects.get().state),(3,'PREPARING','COMMITTED'))

    def test_packed_cancellation_rejects_stale_shipment(self):
        shipment=self.packed(); cm,cr,ca=self.packed_cancel_actors()
        r=self.packed_cancel_request(cm); self.assertEqual(r.status_code,201,r.data); pk=r.data['id']
        self.assertEqual(self.cancel_decision(cr,pk,'verify').status_code,200)
        OrderShipment.objects.filter(pk=shipment.pk).update(tracking_number='CHANGED')
        self.assertEqual(self.cancel_decision(ca,pk,'approve').status_code,409)
        self.product.refresh_from_db(); self.assertEqual(self.product.stock,3)

    def test_dispatched_order_not_eligible_for_packed_cancellation(self):
        self.packed(); dm,dr,da=self.dispatch_actors(); target=self.targets(dm)[0]
        pk=self.proposal(actor=dm,target=target); self.verify(pk,dr)
        self.assertEqual(self.decision(da,pk,'approve').status_code,200)
        cm,_,_=self.packed_cancel_actors()
        self.assertEqual(cm[1].get('/api/crm/approvals/orders/targets/?action=CANCEL_PACKED_COD').data['results'],[])

    def test_rejected_packed_cancellation_invalidates_old_dispatch_evidence(self):
        self.packed(); dm,dr,da=self.dispatch_actors(); t=self.targets(dm)[0]
        dp=self.proposal(actor=dm,target=t); self.verify(dp,dr)
        cm,cr,ca=self.packed_cancel_actors()
        r=self.packed_cancel_request(cm); self.assertEqual(r.status_code,201,r.data); pk=r.data['id']
        self.assertEqual(self.cancel_decision(cr,pk,'verify').status_code,200)
        self.assertEqual(self.cancel_decision(ca,pk,'reject').status_code,200)
        self.assertEqual(self.targets(dm)[0]['last_packed_cancellation_id'],pk)
        self.assertEqual(self.decision(da,dp,'approve').status_code,409)
        self.assertEqual(OrderShipment.objects.get().status,'PREPARING')
