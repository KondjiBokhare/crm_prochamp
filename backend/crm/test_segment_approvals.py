from unittest import skipUnless
from django.db import connection
from django.test import override_settings
from rest_framework.test import APITestCase
from accounts.models import Organization
from .models import Customer, Segment
from . import test_order_fulfillment_approvals as fulfillment


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL approval locks')
@override_settings(SEGMENT_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True)
class SegmentApprovalTests(APITestCase):
    url = '/api/crm/approvals/segments/'
    write = fulfillment.FulfillmentTests.write
    decision = fulfillment.FulfillmentTests.decision

    def actor(self, name, role, stage):
        user, client, secret = fulfillment.FulfillmentTests.actor(self, name, role, None)
        user.crm_permissions = ['segments']
        user.approval_authorities = {'segments': stage} if stage else {}
        user.save(update_fields=['crm_permissions', 'approval_authorities'])
        return user, client, secret

    def setUp(self):
        self.org = Organization.objects.create(name='Segment tenant')
        self.maker = self.actor('segment-maker', 'SALES', 'MAKER')
        self.reviewer = self.actor('segment-reviewer', 'MARKETING', 'REVIEWER')
        self.approver = self.actor('segment-approver', 'MARKETING', 'APPROVER')
        self.customer = Customer.objects.create(organization=self.org, first_name='Buyer', email='buyer@example.com')
        other = Organization.objects.create(name='Other tenant')
        Customer.objects.create(organization=other, first_name='Other buyer', email='other@example.com')

    def proposal(self):
        r = self.write(self.maker, self.url, {'action':'CREATE_SEGMENT','payload':{'name':'Buyers','rule':'all','is_active':True},'reason':'Group active customer accounts.'})
        self.assertEqual(r.status_code, 201, r.data)
        return r.data['id']

    def test_independent_creation_and_tenant_membership(self):
        pk = self.proposal()
        self.assertFalse(Segment.objects.exists())
        self.assertEqual(self.decision(self.reviewer, pk, 'verify').status_code, 200)
        self.assertFalse(Segment.objects.exists())
        self.assertEqual(self.decision(self.approver, pk, 'approve').status_code, 200)
        self.assertEqual(list(Segment.objects.get().customers.all()), [self.customer])

    def test_direct_create_blocked_and_stale_membership(self):
        r = self.maker[1].post('/api/crm/segments/', {'name':'Direct'}, format='json')
        self.assertEqual(r.status_code, 409)
        pk = self.proposal()
        self.assertEqual(self.decision(self.reviewer, pk, 'verify').status_code, 200)
        self.customer.is_active = False
        self.customer.save(update_fields=['is_active'])
        self.assertEqual(self.decision(self.approver, pk, 'approve').status_code, 409)
        self.assertFalse(Segment.objects.exists())
