"""Communications validation and authenticated write boundaries."""
from datetime import timedelta
import uuid
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from accounts.models import Organization
from .models import BusinessApprovalRequest, CommunicationLog, CommunicationTemplate, Customer, Notification, Segment
from . import test_order_fulfillment_approvals as fulfillment


@override_settings(ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True, ACTION_STEP_UP_REQUIRED=False)
class CommunicationSecurityTests(APITestCase):
    dispatch = '/api/crm/communications/dispatch/'
    url = '/api/crm/approvals/communications/'
    decision = fulfillment.FulfillmentTests.decision
    templates = '/api/crm/communication-templates/'
    write = fulfillment.FulfillmentTests.write

    def actor(self, name, stage, org=None):
        actor = fulfillment.FulfillmentTests.actor(self, name, 'OPERATIONS', None, org)
        user = actor[0]
        user.crm_permissions = ['communications']
        user.approval_authorities = {'communications': stage} if stage else {}
        user.save(update_fields=['crm_permissions', 'approval_authorities'])
        return actor

    def setUp(self):
        self.org = Organization.objects.create(name='Communications test')
        self.other = Organization.objects.create(name='Other communications tenant')
        self.maker = self.actor('comms-maker', 'MAKER')
        self.reader = self.actor('comms-reader', None)
        self.reviewer = self.actor('comms-reviewer', 'REVIEWER')
        self.approver = self.actor('comms-approver', 'APPROVER')
        Customer.objects.create(organization=self.org, first_name='Customer', email='local@example.com')
        Customer.objects.create(organization=self.other, first_name='Foreign', email='foreign@example.com')
        self.message = {'channel':'In-app','subject':"Today's update",'body':'Your order is ready. धन्यवाद!', 'audience':'all','type':'general','link':'/orders','templateId':'','scheduledAt':''}
        self.template = {'name':'Order update','channel':'In-app','subject':'Update','body':'Your order is ready.','category':'Transactional','status':'Draft'}

    def test_maker_can_create_template_without_fresh_otp(self):
        response = self.maker[1].post(self.templates, self.template, format='json')
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(CommunicationTemplate.objects.count(), 1)
        self.assertFalse(Notification.objects.exists())

    def proposal(self, actor=None, message=None, **kw):
        return self.write(actor or self.maker,self.url,{'action':'PUBLISH_COMMUNICATION',
            'payload':self.message if message is None else message,'reason':'Verified customer announcement.'},**kw)

    def submit_id(self, **kw):
        response=self.proposal(**kw)
        self.assertEqual(response.status_code,201,response.data)
        return response.data['id']

    def test_read_only_staff_cannot_mutate(self):
        for actor in (self.reader, self.reviewer, self.approver):
            self.assertEqual(actor[1].get(self.templates).status_code, 200)
            self.assertEqual(actor[1].post(self.templates,self.template,format='json').status_code, 403)
            self.assertEqual(self.proposal(actor=actor).status_code,403)
            self.assertEqual(self.write(actor,self.dispatch,self.message).status_code,403)
        self.assertFalse(CommunicationLog.objects.exists())

    def test_legacy_dispatch_blocked_even_with_mfa(self):
        self.assertEqual(self.write(self.maker,self.dispatch,self.message).status_code,409)
        self.assertFalse(CommunicationLog.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_dispatch_requires_fresh_mfa_even_when_global_flag_off(self):
        self.assertEqual(self.proposal(otp=False).status_code,403)
        self.assertFalse(BusinessApprovalRequest.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_dispatch_scopes_recipients_and_consumes_otp(self):
        key=uuid.uuid4()
        pk=self.submit_id(key=key)
        self.assertFalse(Notification.objects.exists())
        self.assertEqual(self.proposal(key=key,otp=False).status_code,201)
        self.assertEqual(self.proposal().status_code,403)
        self.assertEqual(self.approver[1].get(self.url).data['count'],0)
        self.assertEqual(self.decision(self.reviewer,pk,'verify',otp=False).status_code,403)
        self.assertEqual(self.decision(self.reviewer,pk,'verify').status_code,200)
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(CommunicationLog.objects.exists())
        self.assertEqual(self.decision(self.approver,pk,'approve',otp=False).status_code,403)
        key=uuid.uuid4()
        result=self.decision(self.approver,pk,'approve',key=key)
        self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(result.data['status'],'APPLIED')
        self.assertEqual(self.decision(self.approver,pk,'approve',key=key,otp=False).status_code,200)
        self.assertEqual(Notification.objects.get().recipient_emails,['local@example.com'])
        self.assertEqual(CommunicationLog.objects.get().actor,self.approver[0].email)
        self.assertEqual(CommunicationLog.objects.count(),1)

    def test_invalid_inputs_never_publish(self):
        for changes in ({'audience':'unknown'},{'audience':'segment:1 OR 1=1'},{'body':'<script>alert(1)</script>'},{'subject':123},{'link':'//example.com'},{'type':'invalid'},{'body':'x'*2001},{'actor':'spoofed'},{'templateId':True},{'scheduledAt':'invalid'},{'scheduledAt':'2020-01-01T00:00:00Z'}):
            response=self.proposal(message={**self.message,**changes})
            self.assertEqual(response.status_code,400,response.data)
        self.assertFalse(BusinessApprovalRequest.objects.exists())
        self.assertFalse(Notification.objects.exists())

    def test_inactive_or_foreign_segment_not_dispatchable(self):
        for index,(org, active) in enumerate(((self.org,False),(self.other,True))):
            segment=Segment.objects.create(organization=org,name='Invalid segment',is_active=active)
            response=self.proposal(actor=self.actor(f'invalid-segment-{index}','MAKER'),message={**self.message,'audience':f'segment:{segment.pk}'})
            self.assertEqual(response.status_code,404,response.data)
        self.assertFalse(CommunicationLog.objects.exists())

    def test_schedule_is_record_only_and_requires_mfa(self):
        message={**self.message,'scheduledAt':(timezone.now()+timedelta(days=1)).isoformat()}
        self.assertEqual(self.proposal(message=message,otp=False).status_code,403)
        pk=self.submit_id(message=message)
        self.assertEqual(self.decision(self.reviewer,pk,'verify').status_code,200)
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,200)
        self.assertEqual(CommunicationLog.objects.get().status,'Scheduled')
        self.assertFalse(Notification.objects.exists())

    def test_stale_audience_rejected_at_final_approval(self):
        pk=self.submit_id()
        self.assertEqual(self.decision(self.reviewer,pk,'verify').status_code,200)
        Customer.objects.create(organization=self.org,first_name='New customer',email='new@example.com')
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(CommunicationLog.objects.exists())

    def test_final_rejection_never_publishes(self):
        pk=self.submit_id()
        self.assertEqual(self.decision(self.reviewer,pk,'verify').status_code,200)
        result=self.decision(self.approver,pk,'reject')
        self.assertEqual(result.status_code,200,result.data)
        self.assertEqual(result.data['status'],'REJECTED')
        self.assertFalse(Notification.objects.exists())
        self.assertFalse(CommunicationLog.objects.exists())

    def test_foreign_reviewer_cannot_see_or_decide(self):
        pk=self.submit_id()
        foreign=self.actor('foreign-reviewer','REVIEWER',self.other)
        self.assertEqual(foreign[1].get(self.url).data['count'],0)
        self.assertEqual(self.decision(foreign,pk,'verify').status_code,404)
        self.assertFalse(Notification.objects.exists())

    def test_audience_cap_and_duplicate_pending(self):
        from unittest.mock import patch
        with patch('crm.communication_approvals.MAX_RECIPIENTS',0):
            self.assertEqual(self.proposal(actor=self.actor('cap-maker','MAKER')).status_code,409)
        self.submit_id()
        self.assertEqual(self.proposal(actor=self.actor('duplicate-maker','MAKER')).status_code,409)
        self.assertFalse(Notification.objects.exists())

    def test_audience_list_needs_no_segment_module_and_excludes_foreign_and_inactive(self):
        local = Segment.objects.create(organization=self.org,name='Local active')
        Segment.objects.create(organization=self.org,name='Inactive',is_active=False)
        Segment.objects.create(organization=self.other,name='Foreign')
        response = self.maker[1].get('/api/crm/communications/audiences/')
        self.assertEqual(response.status_code,200,response.data)
        self.assertEqual(response.data,[{'id':local.pk,'name':'Local active','status':'Active'}])

    def test_invalid_template_payloads(self):
        for changes in ({'name':'x'},{'body':'<b>invalid</b>'},{'category':'invalid'},{'subject':[]},{'body':'x'*2001},{'organization':self.other.pk}):
            response=self.maker[1].post(self.templates,{**self.template,**changes},format='json')
            self.assertEqual(response.status_code,400,response.data)
        self.assertFalse(CommunicationTemplate.objects.exists())
