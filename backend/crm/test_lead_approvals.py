from unittest import skipUnless
from django.db import connection
from django.test import override_settings
from rest_framework.test import APITestCase
from accounts.models import Organization
from .models import Customer, Lead
from . import test_order_fulfillment_approvals as fulfillment


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL approval locks')
@override_settings(LEAD_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True)
class LeadApprovalTests(APITestCase):
    url = '/api/crm/approvals/leads/'
    write = fulfillment.FulfillmentTests.write
    decision = fulfillment.FulfillmentTests.decision

    def actor(self, name, role, stage, org=None):
        user, client, secret = fulfillment.FulfillmentTests.actor(self, name, role, None, org)
        user.crm_permissions = ['leads']
        user.approval_authorities = {'leads': stage} if stage else {}
        user.save(update_fields=['crm_permissions', 'approval_authorities'])
        return user, client, secret

    def setUp(self):
        self.org = Organization.objects.create(name='Lead tenant')
        self.maker = self.actor('lead-maker', 'SALES', 'MAKER')
        self.reviewer = self.actor('lead-reviewer', 'MARKETING', 'REVIEWER')
        self.approver = self.actor('lead-approver', 'MANAGEMENT', 'APPROVER')
        self.lead = Lead.objects.create(organization=self.org, name='Existing Lead', email='existing@example.com', status='Qualified')

    def submit(self, action, payload, actor=None):
        return self.write(actor or self.maker, self.url, {'action': action, 'payload': payload, 'reason': 'Verified prospect evidence.'})

    def target(self):
        return self.maker[1].get(self.url+'targets/').data['results'][0]

    def apply(self, action, payload):
        r = self.submit(action, payload)
        self.assertEqual(r.status_code, 201, r.data)
        pk = r.data['id']
        r = self.decision(self.reviewer, pk, 'verify')
        self.assertEqual(r.status_code, 200, r.data)
        r = self.decision(self.approver, pk, 'approve')
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data['status'], 'APPLIED')

    def test_create_requires_both_independent_decisions(self):
        r = self.submit('CREATE_LEAD', {'name':'New prospect','email':'new@example.com'})
        self.assertEqual(r.status_code, 201, r.data)
        pk = r.data['id']
        self.assertFalse(Lead.objects.filter(email='new@example.com').exists())
        self.assertEqual(self.approver[1].get(self.url).data['count'], 0)
        self.assertEqual(self.decision(self.reviewer, pk, 'verify').status_code, 200)
        self.assertFalse(Lead.objects.filter(email='new@example.com').exists())
        self.assertEqual(self.decision(self.approver, pk, 'approve').status_code, 200)
        self.assertTrue(Lead.objects.filter(email='new@example.com', organization=self.org, status='New').exists())

    def test_legacy_direct_writes_are_blocked(self):
        client = self.maker[1]; base = '/api/crm/leads/'
        self.assertEqual(client.post(base, {}, format='json').status_code, 409)
        self.assertEqual(client.patch(base+self.lead.lead_code+'/', {'status':'Lost'}, format='json').status_code, 409)
        self.assertEqual(client.post(base+self.lead.lead_code+'/follow-ups/', {}, format='json').status_code, 409)
        self.assertEqual(client.post(base+self.lead.lead_code+'/convert/', {}, format='json').status_code, 409)
        self.assertEqual(client.get(base).status_code, 200)

    def test_edit_and_status(self):
        t = self.target(); details = {**t['details'], 'status':'Proposal', 'estimated_value':'1500.00'}
        self.apply('UPDATE_LEAD', {'lead_id':t['lead_id'],'fingerprint':t['fingerprint'],'details':details})
        self.lead.refresh_from_db(); self.assertEqual(self.lead.status, 'Proposal'); self.assertEqual(str(self.lead.estimated_value),'1500.00')

    def test_assignment_uses_current_tenant_staff(self):
        t = self.target(); staff = self.actor('lead-owner', 'SALES', None)
        self.apply('ASSIGN_LEAD', {'lead_id':t['lead_id'],'fingerprint':t['fingerprint'],'staff_id':staff[0].pk})
        self.lead.refresh_from_db(); self.assertEqual(self.lead.assigned_to,staff[0].email)

    def test_followup_is_logged_only_after_final_approval(self):
        t = self.target()
        self.apply('LOG_FOLLOWUP', {'lead_id':t['lead_id'],'fingerprint':t['fingerprint'],'type':'Call','summary':'Customer requested a quote.'})
        self.lead.refresh_from_db(); self.assertEqual(len(self.lead.follow_ups),1); self.assertEqual(self.lead.follow_ups[0]['by'],self.maker[0].email)

    def test_conversion_creates_scoped_customer(self):
        t = self.target()
        self.apply('CONVERT_LEAD', {'lead_id':t['lead_id'],'fingerprint':t['fingerprint']})
        self.lead.refresh_from_db(); self.assertEqual(self.lead.status,'Converted'); self.assertEqual(self.lead.converted_customer.organization_id,self.org.pk)
        self.assertEqual(Customer.objects.filter(organization=self.org,email=self.lead.email).count(),1)

    def test_stale_target_rejected_at_final_approval(self):
        t = self.target(); r = self.submit('CONVERT_LEAD', {'lead_id':t['lead_id'],'fingerprint':t['fingerprint']})
        self.assertEqual(r.status_code,201,r.data); pk=r.data['id']
        self.assertEqual(self.decision(self.reviewer,pk,'verify').status_code,200)
        Lead.objects.filter(pk=self.lead.pk).update(notes='Changed evidence')
        self.assertEqual(self.decision(self.approver,pk,'approve').status_code,409)
        self.assertFalse(Customer.objects.filter(organization=self.org,email=self.lead.email).exists())

    def test_cross_tenant_targets_and_assignment_not_allowed(self):
        other=Organization.objects.create(name='Other lead tenant')
        foreign=self.actor('foreign-lead','SALES','MAKER',other)
        self.assertEqual(foreign[1].get(self.url+'targets/').data['results'],[])
        t=self.target()
        self.assertEqual(self.submit('ASSIGN_LEAD',{'lead_id':t['lead_id'],'fingerprint':t['fingerprint'],'staff_id':foreign[0].pk}).status_code,409)

    def test_final_rejection_does_not_create_lead(self):
        r=self.submit('CREATE_LEAD',{'name':'Rejected','email':'reject@example.com'})
        self.assertEqual(r.status_code,201,r.data); pk=r.data['id']
        self.assertEqual(self.decision(self.reviewer,pk,'verify').status_code,200)
        self.assertEqual(self.decision(self.approver,pk,'reject').status_code,200)
        self.assertFalse(Lead.objects.filter(email='reject@example.com').exists())

    def test_existing_active_customer_is_linked(self):
        customer=Customer.objects.create(organization=self.org, first_name='Existing', email=self.lead.email)
        t=self.target(); self.apply('CONVERT_LEAD', {'lead_id':t['lead_id'],'fingerprint':t['fingerprint']})
        self.lead.refresh_from_db(); self.assertEqual(self.lead.converted_customer_id,customer.pk)
        self.assertEqual(Customer.objects.filter(organization=self.org,email=self.lead.email).count(),1)

    def test_invalid_stage_and_missing_mfa_do_not_create_proposal(self):
        body={'action':'CREATE_LEAD','payload':{'name':'Blocked','email':'blocked@example.com'},'reason':'Verified prospect evidence.'}
        self.assertEqual(self.write(self.maker,self.url,body,otp=False).status_code,403)
        self.assertEqual(self.write(self.reviewer,self.url,body).status_code,403)
        self.assertFalse(Lead.objects.filter(email='blocked@example.com').exists())
