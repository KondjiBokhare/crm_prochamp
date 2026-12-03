"""PostgreSQL integration tests; real approval engine and action MFA, no send."""
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch
from django.db import connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from accounts.models import Organization
from .models import Campaign, CampaignResponse, Customer, Segment, BusinessApprovalRequest as Approval
from .campaign_approvals import CREATE, EDIT, SCHEDULE, PAUSE, CANCEL
from . import test_return_approvals as return_fixtures
from . import test_order_fulfillment_approvals as fulfillment_fixtures


@skipUnless(connection.vendor=='postgresql','Requires PostgreSQL tenant locks')
@override_settings(CAMPAIGN_APPROVAL_REQUIRED=True,ACTION_QUOTA_ENABLED=False,STAFF_TOTP_REQUIRED=True)
class CampaignApprovalTests(APITestCase):
    url='/api/crm/approvals/campaigns/'
    write=return_fixtures.ReturnApprovalTests.write
    decision=fulfillment_fixtures.FulfillmentTests.decision

    def actor(self,name,role,stage,org=None):
        user,client,secret=fulfillment_fixtures.FulfillmentTests.actor(self,name,role,None,org)
        user.crm_permissions=['campaigns','segments'];user.approval_authorities={'campaigns':stage} if stage else {}
        user.save(update_fields=['crm_permissions','approval_authorities'])
        return user,client,secret

    def setUp(self):
        self.org=Organization.objects.create(name='Campaign tenant')
        self.segment=Segment.objects.create(organization=self.org,name='PC buyers')
        self.customer=Customer.objects.create(organization=self.org,first_name='Buyer',email='buyer@example.com')
        self.segment.customers.add(self.customer)
        self.maker=self.actor('campaign-maker','MARKETING','MAKER')
        self.reviewer=self.actor('campaign-reviewer','OPERATIONS','REVIEWER')
        self.approver=self.actor('campaign-approver','FINANCE','APPROVER')
        self.readonly=self.actor('campaign-readonly','MARKETING',None)

    def details(self,**kw):return {'name':'Upgrade week','description':'Planning only','segment_id':self.segment.pk,'campaign_type':'EMAIL','subject':'Upgrade offer','message':'Check out our upcoming products.',**kw}
    def submit(self,action=CREATE,payload=None,actor=None,**kw):return self.write(actor or self.maker,self.url,{'action':action,'payload':self.details() if payload is None else payload,'reason':'Campaign content and audience planning checked.'},**kw)
    def proposal(self,action=CREATE,payload=None):
        response=self.submit(action,payload);self.assertEqual(response.status_code,201,response.data);return response.data['id']
    def verify(self,pk):
        response=self.decision(self.reviewer,pk,'verify');self.assertEqual(response.status_code,200,response.data)
    def approve(self,pk):
        self.verify(pk);response=self.decision(self.approver,pk,'approve');self.assertEqual(response.status_code,200,response.data);return response
    def draft(self):self.approve(self.proposal());return Campaign.objects.get()
    def target(self,row):
        response=self.maker[1].get(self.url+'targets/');self.assertEqual(response.status_code,200,response.data);t=next(v for v in response.data['results'] if v['campaign_id']==row.pk)
        return {'campaign_id':row.pk,'expected_fingerprint':t['fingerprint']}
    def schedule(self,row,**kw):return {**self.target(row),'scheduled_at':(timezone.now()+timedelta(days=2)).isoformat(),**kw}

    def test_creation_separate_stages_and_idempotent_replay(self):
        import uuid
        key=uuid.uuid4();response=self.submit(key=key);self.assertEqual(response.status_code,201,response.data);pk=response.data['id']
        self.assertEqual(self.submit(key=key,otp=False).data['id'],pk)
        self.assertFalse(Campaign.objects.exists());self.assertEqual(self.approver[1].get(self.url).data['count'],0)
        self.verify(pk);self.assertFalse(Campaign.objects.exists())
        result=self.decision(self.approver,pk,'approve');self.assertEqual(result.status_code,200,result.data)
        campaign=Campaign.objects.get();self.assertEqual(campaign.status,'DRAFT');self.assertIsNone(campaign.scheduled_at);self.assertFalse(CampaignResponse.objects.exists());self.assertEqual(campaign.created_by_id,self.maker[0].pk)

    def test_edit_schedule_unschedule_cancel_and_no_send(self):
        row=self.draft();self.approve(self.proposal(EDIT,{**self.target(row),'details':self.details(subject='Updated subject')}));row.refresh_from_db();self.assertEqual(row.subject,'Updated subject')
        pk=self.proposal(SCHEDULE,self.schedule(row));self.approve(pk);row.refresh_from_db();self.assertEqual(row.status,'SCHEDULED');self.assertIsNone(row.started_at);self.assertFalse(CampaignResponse.objects.exists())
        self.approve(self.proposal(PAUSE,self.target(row)));row.refresh_from_db();self.assertEqual(row.status,'DRAFT');self.assertIsNone(row.scheduled_at)
        self.approve(self.proposal(CANCEL,self.target(row)));row.refresh_from_db();self.assertEqual(row.status,'CANCELLED');self.assertFalse(CampaignResponse.objects.exists())

    def test_stale_membership_and_expired_schedule_block(self):
        row=self.draft();pk=self.proposal(SCHEDULE,self.schedule(row));self.verify(pk)
        self.segment.customers.add(Customer.objects.create(organization=self.org,first_name='Another',email='other@example.com'))
        r=self.decision(self.approver,pk,'approve');self.assertEqual(r.status_code,409,r.data);row.refresh_from_db();self.assertEqual(row.status,'DRAFT')
        self.assertEqual(self.decision(self.approver,pk,'reject').status_code,200)
        r=self.submit(SCHEDULE,self.schedule(row,scheduled_at=(timezone.now()-timedelta(days=1)).isoformat()));self.assertEqual(r.status_code,409,r.data)

    def test_cross_tenant_empty_and_injected_fields(self):
        other=Organization.objects.create(name='Other campaign tenant');segment=Segment.objects.create(organization=other,name='Other')
        self.assertEqual(self.submit(payload=self.details(segment_id=segment.pk)).status_code,409)
        self.assertEqual(self.submit(payload=self.details(status='RUNNING')).status_code,400)
        self.assertEqual(self.submit(payload=self.details(budget=10000)).status_code,400)
        row=self.draft();self.segment.customers.clear();self.assertEqual(self.submit(SCHEDULE,self.schedule(row)).status_code,409)

    def test_direct_writes_and_segment_cascade_blocked(self):
        row=self.draft();client=self.maker[1]
        self.assertEqual(client.post('/api/crm/campaigns/',self.details(),format='json').status_code,409)
        self.assertEqual(client.patch(f'/api/crm/campaigns/{row.pk}/',{'status':'RUNNING'},format='json').status_code,409)
        self.assertEqual(client.delete(f'/api/crm/campaigns/{row.pk}/').status_code,409)
        self.assertEqual(client.post('/api/crm/campaign-responses/',{},format='json').status_code,409)
        self.assertEqual(client.delete(f'/api/crm/segments/{self.segment.pk}/').status_code,409)
        self.approve(self.proposal(SCHEDULE,self.schedule(row)))
        self.assertEqual(client.patch(f'/api/crm/segments/{self.segment.pk}/',{'name':'Altered'},format='json').status_code,409)

    def test_authority_duplicate_and_rejection(self):
        self.assertEqual(self.submit(actor=self.readonly).status_code,403)
        self.assertEqual(self.submit(actor=self.reviewer).status_code,403)
        self.assertEqual(self.submit(otp=False).status_code,403)
        pk=self.proposal();self.assertEqual(self.submit(payload=self.details(name='UPGRADE WEEK')).status_code,409)
        self.verify(pk);r=self.decision(self.approver,pk,'reject');self.assertEqual(r.status_code,200,r.data);self.assertFalse(Campaign.objects.exists())

    def test_stale_record_and_legacy_running_excluded(self):
        row=self.draft();pk=self.proposal(EDIT,{**self.target(row),'details':self.details(subject='New')});self.verify(pk)
        Campaign.objects.filter(pk=row.pk).update(status='RUNNING')
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.assertEqual(self.maker[1].get(self.url+'targets/').data['results'],[])

    def test_audit_failure_rolls_back(self):
        pk=self.proposal();self.verify(pk)
        with patch('crm.campaign_approvals.create_audit_log',side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):self.decision(self.approver,pk,'approve')
        self.assertFalse(Campaign.objects.exists());self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')
