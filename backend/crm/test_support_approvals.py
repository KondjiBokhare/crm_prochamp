"""Targeted local service desk tests; no financial provider calls."""
from unittest import skipUnless
from unittest.mock import patch
from django.db import connection
from django.test import override_settings
from rest_framework.test import APITestCase, APIClient
from accounts.models import Organization
from .test_checkout_allocation import CheckoutFixtures
from . import test_return_approvals as returns_fixtures
from . import test_order_fulfillment_approvals as fulfillment_fixtures
from .models import SupportTicket as Ticket, SupportTicketMessage as Message, BusinessApprovalRequest as Approval, Notification, Order, RazorpayRefund, StockMovement
from .support_approvals import STATUS, PRIORITY, ASSIGN


@skipUnless(connection.vendor=='postgresql','Requires PostgreSQL tenant locks')
@override_settings(SUPPORT_APPROVAL_REQUIRED=True,SECURE_CHECKOUT_ENABLED=True,PRODUCT_CREATE_APPROVAL_REQUIRED=True,
    COUPON_APPROVAL_REQUIRED=True,ACTION_QUOTA_ENABLED=False,RAZORPAY_TEST_ENABLED=False,RAZORPAY_WEBHOOK_ENABLED=False,
    CHECKOUT_RESERVATION_TEST_MODE=False,STAFF_TOTP_REQUIRED=True)
class SupportApprovalTests(CheckoutFixtures, APITestCase):
    url='/api/crm/approvals/support/'
    intake_url='/api/storefront/account/support-tickets/'
    write=returns_fixtures.ReturnApprovalTests.write
    decision=fulfillment_fixtures.FulfillmentTests.decision

    def actor(self,name,role,stage,org=None):
        user,client,secret=fulfillment_fixtures.FulfillmentTests.actor(self,name,role,None,org)
        user.crm_permissions=['support'];user.approval_authorities={'support':stage} if stage else {}
        user.save(update_fields=['crm_permissions','approval_authorities'])
        return user,client,secret

    def setUp(self):
        super().setUp()
        self.maker=self.actor('ticket-maker','SUPPORT','MAKER')
        self.reviewer=self.actor('ticket-reviewer','OPERATIONS','REVIEWER')
        self.approver=self.actor('ticket-approver','FINANCE','APPROVER')
        r=self.intake();self.assertEqual(r.status_code,201,r.data)
        self.ticket=Ticket.objects.get();self.detail=f'/api/crm/support-tickets/{self.ticket.ticket_code}/'
        self.customer_detail=f'{self.intake_url}{self.ticket.ticket_code}/'

    def intake(self,**kw):
        return self.client.post(self.intake_url,{'subject':'Product issue','description':'Please investigate my product issue.', 'category':'Other',**kw},format='json')

    def target(self):
        r=self.maker[1].get(self.url+'targets/');self.assertEqual(r.status_code,200,r.data)
        return next(t for t in r.data['results'] if t['ticket_id']==self.ticket.pk)

    def submit(self,action=STATUS,target=None,**changes):
        t=target or self.target()
        if not changes:changes={'status':'Resolved','resolution':'The customer received troubleshooting instructions.'}
        return self.write(self.maker,self.url,{'action':action,'payload':{'ticket_id':t['ticket_id'],'expected_fingerprint':t['fingerprint'],**changes},'reason':'Investigated ticket'})

    def propose(self,action=STATUS,**changes):
        r=self.submit(action,**changes);self.assertEqual(r.status_code,201,r.data);return r.data['id']

    def verify(self,pk):
        r=self.decision(self.reviewer,pk,'verify');self.assertEqual(r.status_code,200,r.data)

    def approve(self,pk):
        self.verify(pk);r=self.decision(self.approver,pk,'approve');self.assertEqual(r.status_code,200,r.data)

    def test_resolve_then_close_requires_independent_approval_and_resolution(self):
        pk=self.propose();self.assertEqual(self.approver[1].get(self.url).data['count'],0)
        self.verify(pk);self.ticket.refresh_from_db();self.assertEqual(self.ticket.status,'Open')
        r=self.decision(self.approver,pk,'approve');self.assertEqual(r.status_code,200,r.data)
        self.ticket.refresh_from_db();self.assertEqual(self.ticket.status,'Resolved')
        self.assertEqual(Message.objects.filter(ticket=self.ticket,is_internal=False).count(),2)
        self.assertEqual(Notification.objects.filter(source='support-approval').count(),1)
        self.assertEqual(self.submit(status='Closed').status_code,400)
        self.approve(self.propose(status='Closed',resolution='The support investigation is complete.'))
        self.ticket.refresh_from_db();self.assertEqual(self.ticket.status,'Closed')
        self.assertFalse(RazorpayRefund.objects.exists());self.assertFalse(StockMovement.objects.exists())

    def test_assign_live_same_tenant_maker_and_priority(self):
        self.assertEqual(self.submit(ASSIGN,assignee_id=self.reviewer[0].pk).status_code,409)
        self.approve(self.propose(ASSIGN,assignee_id=self.maker[0].pk))
        self.ticket.refresh_from_db();self.assertEqual(self.ticket.assigned_to,self.maker[0].email)
        self.approve(self.propose(PRIORITY,priority='Urgent'))
        self.ticket.refresh_from_db();self.assertEqual(self.ticket.priority,'Urgent')

    def test_direct_writes_and_invalid_payload_are_blocked(self):
        self.assertEqual(self.maker[1].patch(self.detail,{'status':'Resolved'},format='json').status_code,409)
        r=self.maker[1].post('/api/crm/support-tickets/',{'customerName':'Test','customerEmail':'test@example.com','subject':'Ticket subject','description':'Ticket description'},format='json')
        self.assertEqual(r.status_code,409,r.data)
        self.assertEqual(self.submit(status='Resolved').status_code,400)
        self.assertEqual(self.submit(status='Closed',resolution='A reason for closure.').status_code,409)
        self.assertEqual(self.submit(status='Resolved',resolution='A valid resolution.',refund_amount=100).status_code,400)
        self.assertEqual(self.client.post(self.intake_url+'import-legacy/',{'tickets':[]},format='json').status_code,409)

    def test_customer_ownership_and_linked_order_validation(self):
        other=APIClient();other.force_authenticate(self.make_customer('ticket-other'))
        self.assertEqual(other.get(self.customer_detail).status_code,404)
        self.assertEqual(other.post(self.customer_detail+'messages/',{'text':'Wrong customer'},format='json').status_code,404)
        self.assertEqual(self.intake(orderId='NOT-OWNED').status_code,409)
        self.assertEqual(self.intake(status='Resolved').status_code,400)
        self.assertEqual(self.send().status_code,201)
        order=Order.objects.get();r=self.intake(orderId=order.order_number);self.assertEqual(r.status_code,201,r.data)
        self.ticket=Ticket.objects.get(order_id=order.order_number)
        self.assertEqual(self.target()['linked_order']['order_number'],order.order_number)
        self.approve(self.propose());order.refresh_from_db();self.assertEqual(order.status,'CONFIRMED')
        self.product.refresh_from_db();self.assertEqual(self.product.stock,3)

    def test_customer_reply_invalidates_pending_proposal(self):
        pk=self.propose();self.verify(pk)
        self.assertEqual(self.client.post(self.customer_detail+'messages/',{'text':'The issue still exists.'},format='json').status_code,201)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.ticket.refresh_from_db();self.assertEqual(self.ticket.status,'Open')

    def test_rejection_duplicate_and_mfa(self):
        t=self.target();body={'action':STATUS,'payload':{'ticket_id':t['ticket_id'],'expected_fingerprint':t['fingerprint'],'status':'In Progress'},'reason':'Investigate'}
        self.assertEqual(self.write(self.maker,self.url,body,otp=False).status_code,403)
        r=self.write(self.maker,self.url,body);self.assertEqual(r.status_code,201,r.data);pk=r.data['id']
        self.assertEqual(self.write(self.maker,self.url,body).status_code,409)
        self.verify(pk);self.assertEqual(self.decision(self.approver,pk,'reject').status_code,200)
        self.ticket.refresh_from_db();self.assertEqual(self.ticket.status,'Open')

    def test_assignment_revalidated_and_cross_tenant_blocked(self):
        foreign=self.actor('ticket-foreign','SUPPORT','MAKER',Organization.objects.create(name='Other tenant'))
        self.assertEqual(foreign[1].get(self.url+'targets/').data['results'],[])
        self.assertEqual(self.submit(ASSIGN,assignee_id=foreign[0].pk).status_code,409)
        other=self.actor('ticket-assignee','SUPPORT','MAKER')
        pk=self.propose(ASSIGN,assignee_id=other[0].pk);self.verify(pk)
        other[0].is_active=False;other[0].save(update_fields=['is_active'])
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)

    def test_assigned_reply_permission_and_internal_note_privacy(self):
        self.assertEqual(self.maker[1].post(self.detail+'messages/',{'text':'Before assignment','is_internal':True},format='json').status_code,403)
        self.approve(self.propose(ASSIGN,assignee_id=self.maker[0].pk))
        self.assertEqual(self.reviewer[1].post(self.detail+'messages/',{'text':'Reviewer note','is_internal':True},format='json').status_code,403)
        r=self.maker[1].post(self.detail+'messages/',{'text':'Internal investigation','is_internal':True},format='json');self.assertEqual(r.status_code,201,r.data)
        r=self.client.get(self.customer_detail);self.assertEqual(r.status_code,200,r.data)
        self.assertEqual(r.data['internalNotes'],[]);self.assertNotIn('Internal investigation',str(r.data['messages']))

    def test_customer_rate_limit_and_audit_rollback(self):
        for _ in range(9):self.assertEqual(self.intake().status_code,201)
        self.assertEqual(self.intake().status_code,429)
        pk=self.propose();self.verify(pk)
        with patch('crm.support_approvals.create_audit_log',side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(self.approver,pk,'approve')
        self.ticket.refresh_from_db();self.assertEqual(self.ticket.status,'Open')
        self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')
        self.assertFalse(Notification.objects.filter(source='support-approval').exists())
