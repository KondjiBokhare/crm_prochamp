"""Local PostgreSQL shipment authorization tests; no real courier or payment calls."""
import uuid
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
from .shipment_approvals import PACK, DISPATCH


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL checkout locks')
@override_settings(SHIPMENT_APPROVAL_REQUIRED=True, ORDER_FULFILLMENT_APPROVAL_REQUIRED=True, SECURE_CHECKOUT_ENABLED=True,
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
