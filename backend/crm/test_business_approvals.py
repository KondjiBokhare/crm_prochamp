from datetime import timedelta
import uuid
from unittest.mock import patch

import pyotp
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.mfa_service import cipher
from accounts.models import Organization, TotpDevice, User
from accounts.views import issue_session_tokens
from .models import ApprovalActionReceipt, AuditLog, BusinessApprovalRequest as Approval, Category


@override_settings(CATEGORY_CREATE_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True)
class BusinessApprovalTests(APITestCase):
    url = '/api/crm/approvals/categories/'
    direct = '/api/crm/categories/'

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Approval tenant A')
        self.other = Organization.objects.create(name='Approval tenant B')
        self.maker = self.actor('maker', 'MAKER')
        self.reviewer = self.actor('reviewer', 'REVIEWER')
        self.approver = self.actor('approver', 'APPROVER')

    def actor(self, name, stage, org=None, **kwargs):
        user = User.objects.create_user(email=f'{name}@example.com', organization=org or self.org,
            role=kwargs.pop('role', 'OPERATIONS'), crm_permissions=kwargs.pop('crm_permissions', ['categories']),
            approval_authorities={'categories': stage} if stage else {}, **kwargs)
        secret = pyotp.random_base32()
        TotpDevice.objects.create(user=user, confirmed_at=timezone.now(), encrypted_secret=cipher().encrypt(secret.encode()).decode())
        token, _ = issue_session_tokens(user, mfa_verified=True)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        return user, client, secret

    def otp(self, actor):
        return pyotp.TOTP(actor[2]).now()

    def submit(self, actor=None, name='Test category', **kwargs):
        actor = actor or self.maker
        return actor[1].post(self.url, {'payload': {'name': name}, 'reason': 'Catalog expansion'}, format='json',
            HTTP_X_ACTION_OTP=kwargs.get('code', self.otp(actor)))

    def decide(self, actor, row, decision, note='Evidence checked', **kwargs):
        return actor[1].post(f'{self.url}{row}/decision/', {'decision': decision, 'note': note}, format='json',
            HTTP_X_ACTION_OTP=kwargs.get('code', self.otp(actor)))

    def proposal(self):
        response = self.submit()
        self.assertEqual(response.status_code, 201, response.data)
        return response.data['id']

    def verify(self, row):
        response = self.decide(self.reviewer, row, 'verify')
        self.assertEqual(response.status_code, 200, response.data)

    def test_workspace_capabilities_reflect_live_policy_and_authority(self):
        url = self.url + 'capabilities/'
        for actor, stage in ((self.maker, 'MAKER'), (self.reviewer, 'REVIEWER'), (self.approver, 'APPROVER')):
            response = actor[1].get(url)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.data, {'enabled': True, 'stage': stage})
        reader = self.actor('reader', None)
        self.assertEqual(reader[1].get(url).data, {'enabled': True, 'stage': None})
        User.objects.filter(pk=self.maker[0].pk).update(approval_authorities={})
        self.assertEqual(self.maker[1].get(url).data, {'enabled': True, 'stage': None})
        with override_settings(CATEGORY_CREATE_APPROVAL_REQUIRED=False):
            self.assertEqual(self.reviewer[1].get(url).data, {'enabled': False, 'stage': None})

    def test_workspace_capabilities_require_category_page_access(self):
        url = self.url + 'capabilities/'
        denied = self.actor('no-page', 'MAKER', crm_permissions=[])
        self.assertEqual(denied[1].get(url).status_code, 403)
        self.assertIn(APIClient().get(url).status_code, (401, 403))

    def test_three_person_approval_only_final_creates_category(self):
        row = self.proposal()
        self.assertFalse(Category.objects.exists())
        self.assertEqual(self.approver[1].get(self.url).data['count'], 0)
        self.assertEqual(self.reviewer[1].get(self.url).data['count'], 1)
        self.assertEqual(self.decide(self.approver, row, 'approve').status_code, 404)
        self.verify(row)
        self.assertFalse(Category.objects.exists())
        self.assertEqual(self.reviewer[1].get(self.url).data['count'], 0)
        self.assertEqual(self.approver[1].get(self.url).data['count'], 1)
        response = self.decide(self.approver, row, 'approve')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['status'], 'APPLIED')
        self.assertTrue(Category.objects.filter(pk=response.data['result_id'], organization=self.org, name='Test category').exists())
        self.assertEqual(AuditLog.objects.filter(entity_type='BusinessApprovalRequest').count(), 3)
        self.assertEqual(AuditLog.objects.filter(entity_type='Category').count(), 1)
        self.assertEqual(self.decide(self.approver, row, 'approve').status_code, 404)
        self.assertEqual(Category.objects.count(), 1)

    def test_reviewer_rejection_requires_reason_and_never_reaches_approver(self):
        row = self.proposal()
        self.assertEqual(self.decide(self.reviewer, row, 'reject', note=' ').status_code, 400)
        self.assertEqual(self.decide(self.reviewer, row, 'reject').status_code, 200)
        self.assertEqual(Approval.objects.get(pk=row).status, 'REJECTED')
        self.assertEqual(self.approver[1].get(self.url).data['count'], 0)
        self.assertFalse(Category.objects.exists())

    def test_final_rejection_never_creates_category(self):
        row = self.proposal()
        self.verify(row)
        self.assertEqual(self.decide(self.approver, row, 'reject').status_code, 200)
        self.assertEqual(Approval.objects.get(pk=row).status, 'REJECTED')
        self.assertFalse(Category.objects.exists())

    def test_direct_and_bulk_creation_cannot_bypass_pilot(self):
        for actor in (self.maker, self.reviewer, self.approver):
            for data in ({'name': 'Bypass'}, [{'name': 'Bulk bypass'}]):
                self.assertEqual(actor[1].post(self.direct, data, format='json').status_code, 409)
        self.assertFalse(Category.objects.exists())

    def test_wrong_role_and_cross_tenant_are_denied(self):
        row = self.proposal()
        other = self.actor('other-reviewer', 'REVIEWER', self.other)
        no_grant = self.actor('no-grant', None)
        self.assertEqual(other[1].get(self.url).data['count'], 0)
        self.assertEqual(self.decide(other, row, 'verify').status_code, 404)
        self.assertEqual(no_grant[1].get(self.url).status_code, 403)
        self.assertEqual(self.submit(self.reviewer).status_code, 403)
        self.assertEqual(self.decide(self.maker, row, 'verify').status_code, 403)
        self.assertEqual(self.decide(self.reviewer, row, 'approve').status_code, 400)

    def test_same_person_cannot_review_after_role_grant_change(self):
        row = self.proposal()
        User.objects.filter(pk=self.maker[0].pk).update(approval_authorities={'categories': 'REVIEWER'})
        # Self proposals are excluded from the review queue even after reassignment.
        self.assertEqual(self.maker[1].get(self.url).data['count'], 0)
        # Use a distinct next-step TOTP rather than reusing the submit code.
        device = TotpDevice.objects.get(user=self.maker[0])
        # Use the next TOTP counter, accepted within the existing one-step window.
        code = pyotp.TOTP(self.maker[2]).generate_otp(device.last_counter + 1)
        self.assertEqual(self.decide(self.maker, row, 'verify', code=code).status_code, 403)
        self.assertEqual(Approval.objects.get(pk=row).status, 'PENDING_REVIEW')

    def test_revoked_maker_or_reviewer_blocks_execution(self):
        row = self.proposal()
        self.verify(row)
        User.objects.filter(pk=self.reviewer[0].pk).update(approval_authorities={})
        self.assertEqual(self.decide(self.approver, row, 'approve').status_code, 409)
        self.assertFalse(Category.objects.exists())

    def test_expired_and_duplicate_proposals(self):
        row = self.proposal()
        another = self.actor('another-maker', 'MAKER')
        self.assertEqual(self.submit(another, 'test CATEGORY').status_code, 409)
        Approval.objects.filter(pk=row).update(expires_at=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.reviewer[1].get(self.url).data['count'], 0)
        self.assertEqual(self.decide(self.reviewer, row, 'verify').status_code, 409)
        self.assertFalse(Category.objects.exists())

    def test_fresh_mfa_required_and_replay_denied(self):
        self.assertEqual(self.submit(code='').status_code, 403)
        code = self.otp(self.maker)
        self.assertEqual(self.submit(code=code).status_code, 201)
        self.assertEqual(self.submit(name='Another category', code=code).status_code, 403)
        self.assertEqual(Approval.objects.count(), 1)

    def test_conflicting_category_at_final_approval_is_not_overwritten(self):
        row = self.proposal()
        self.verify(row)
        Category.objects.create(organization=self.org, name='TEST CATEGORY')
        self.assertEqual(self.decide(self.approver, row, 'approve').status_code, 409)
        self.assertEqual(Approval.objects.get(pk=row).status, 'PENDING_APPROVAL')
        self.assertEqual(Category.objects.count(), 1)

    def test_audit_failure_rolls_back_final_creation_and_decision(self):
        row = self.proposal()
        self.verify(row)
        with patch('crm.business_approvals.create_audit_log', side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):
                self.decide(self.approver, row, 'approve')
        self.assertFalse(Category.objects.exists())
        self.assertEqual(Approval.objects.get(pk=row).status, 'PENDING_APPROVAL')

    @override_settings(ACTION_QUOTA_ENABLED=True)
    def test_existing_normal_write_quota_blocks_submission(self):
        with patch('accounts.action_quotas.quota_snapshot', return_value={'allowed': False, 'retry_after': 60}) as reserve:
            self.assertEqual(self.submit().status_code, 429)
        self.assertEqual(reserve.call_args.kwargs['emergency'], False)
        self.assertEqual(reserve.call_args.args[1], 'category-approval-list:create')
        self.assertFalse(Approval.objects.exists())

    def status_submit(self, category, actor=None, active=None, expected=None, **kwargs):
        actor = actor or self.maker
        return actor[1].post(self.url, {'action': 'SET_STATUS', 'payload': {
            'category_id': category.pk,
            'expected_active': category.is_active if expected is None else expected,
            'active': not category.is_active if active is None else active,
        }, 'reason': 'Catalogue visibility update'}, format='json',
            HTTP_X_ACTION_OTP=kwargs.get('code', self.otp(actor)))

    def test_direct_status_patch_cannot_bypass_approval(self):
        category = Category.objects.create(organization=self.org, name='Existing')
        reader = self.actor('status-reader', None)
        for actor in (self.maker, self.reviewer, self.approver, reader):
            response = actor[1].patch(f'{self.direct}{category.pk}/status/', {'active': False}, format='json')
            self.assertEqual(response.status_code, 409, response.data)
        category.refresh_from_db()
        self.assertTrue(category.is_active)

    def test_status_changes_only_after_final_approval_both_directions(self):
        for active in (True, False):
            category = Category.objects.create(organization=self.org, name=f'Existing {active}', is_active=active)
            # Separate people/OTP counters for the second independent request.
            if not active:
                self.maker = self.actor('maker2', 'MAKER')
                self.reviewer = self.actor('reviewer2', 'REVIEWER')
                self.approver = self.actor('approver2', 'APPROVER')
            response = self.status_submit(category)
            self.assertEqual(response.status_code, 201, response.data)
            row = response.data['id']
            self.assertEqual(response.data['payload']['expected_active'], active)
            self.assertEqual(self.approver[1].get(self.url).data['count'], 0)
            category.refresh_from_db()
            self.assertEqual(category.is_active, active)
            self.verify(row)
            category.refresh_from_db()
            self.assertEqual(category.is_active, active)
            response = self.decide(self.approver, row, 'approve')
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data['result_id'], category.pk)
            category.refresh_from_db()
            self.assertEqual(category.is_active, not active)
            self.assertEqual(self.decide(self.approver, row, 'approve').status_code, 404)
        self.assertEqual(Category.objects.count(), 2)
        self.assertEqual(AuditLog.objects.filter(entity_type='Category', action='UPDATE').count(), 2)

    def test_status_rejection_does_not_change_category(self):
        category = Category.objects.create(organization=self.org, name='Existing')
        response = self.status_submit(category)
        self.assertEqual(response.status_code, 201, response.data)
        row = response.data['id']
        self.verify(row)
        self.assertEqual(self.decide(self.approver, row, 'reject').status_code, 200)
        category.refresh_from_db()
        self.assertTrue(category.is_active)

    def test_status_stale_snapshot_blocks_final_approval(self):
        category = Category.objects.create(organization=self.org, name='Existing')
        response = self.status_submit(category)
        self.assertEqual(response.status_code, 201, response.data)
        row = response.data['id']
        self.verify(row)
        Category.objects.filter(pk=category.pk).update(updated_at=timezone.now() + timedelta(seconds=1))
        self.assertEqual(self.decide(self.approver, row, 'approve').status_code, 409)
        category.refresh_from_db()
        self.assertTrue(category.is_active)
        self.assertEqual(Approval.objects.get(pk=row).status, 'PENDING_APPROVAL')

    def test_status_scope_duplicate_and_invalid_proposals(self):
        category = Category.objects.create(organization=self.org, name='Existing')
        foreign = Category.objects.create(organization=self.other, name='Foreign')
        self.assertEqual(self.status_submit(foreign, code='').status_code, 403)
        self.assertEqual(self.status_submit(foreign).status_code, 409)
        maker2 = self.actor('status-maker2', 'MAKER')
        maker3 = self.actor('status-maker3', 'MAKER')
        maker4 = self.actor('status-maker4', 'MAKER')
        self.assertEqual(self.status_submit(category, maker2, active=True).status_code, 400)
        self.assertEqual(self.status_submit(category, maker3).status_code, 201)
        self.assertEqual(self.status_submit(category, maker4).status_code, 409)
        self.assertEqual(self.status_submit(category, self.reviewer).status_code, 403)
        self.assertEqual(Approval.objects.count(), 1)

    def test_status_audit_failure_rolls_back(self):
        category = Category.objects.create(organization=self.org, name='Existing')
        response = self.status_submit(category)
        self.assertEqual(response.status_code, 201, response.data)
        row = response.data['id']
        self.verify(row)
        with patch('crm.business_approvals.create_audit_log', side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):
                self.decide(self.approver, row, 'approve')
        category.refresh_from_db()
        self.assertTrue(category.is_active)
        self.assertEqual(Approval.objects.get(pk=row).status, 'PENDING_APPROVAL')


    def keyed_submit(self, actor, key, name='Keyed category', code=None):
        return actor[1].post(self.url, {'payload': {'name': name}, 'reason': 'Catalog expansion'}, format='json',
            HTTP_IDEMPOTENCY_KEY=key, HTTP_X_ACTION_OTP=self.otp(actor) if code is None else code)

    def keyed_decision(self, actor, row, key, decision, code=None):
        return actor[1].post(f'{self.url}{row}/decision/', {'decision': decision, 'note': 'Checked'}, format='json',
            HTTP_IDEMPOTENCY_KEY=key, HTTP_X_ACTION_OTP=self.otp(actor) if code is None else code)

    def test_committed_submission_replay_does_not_repeat_mfa_or_audit(self):
        key = str(uuid.uuid4())
        first = self.keyed_submit(self.maker, key)
        self.assertEqual(first.status_code, 201, first.data)
        second = self.keyed_submit(self.maker, key, code='')
        self.assertEqual(second.status_code, 201, second.data)
        self.assertEqual(second['Idempotency-Replayed'], 'true')
        self.assertEqual(second.data['id'], first.data['id'])
        self.assertEqual(Approval.objects.count(), 1)
        self.assertEqual(ApprovalActionReceipt.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(entity_type='BusinessApprovalRequest').count(), 1)

    def test_key_reuse_with_changed_payload_is_conflict(self):
        key = str(uuid.uuid4())
        self.assertEqual(self.keyed_submit(self.maker, key).status_code, 201)
        self.assertEqual(self.keyed_submit(self.maker, key, name='Different', code='').status_code, 409)
        self.assertEqual(Approval.objects.count(), 1)

    def test_receipt_is_scoped_and_requires_live_authority(self):
        key = str(uuid.uuid4())
        self.assertEqual(self.keyed_submit(self.maker, key).status_code, 201)
        other = self.actor('other-maker-key', 'MAKER', self.other)
        self.assertEqual(self.keyed_submit(other, key, code='').status_code, 403)
        self.assertEqual(self.keyed_submit(other, key).status_code, 201)
        User.objects.filter(pk=self.maker[0].pk).update(approval_authorities={})
        self.assertEqual(self.keyed_submit(self.maker, key, code='').status_code, 403)
        self.assertEqual(ApprovalActionReceipt.objects.count(), 2)

    def test_final_decision_replay_never_reexecutes_category_write(self):
        row = self.proposal()
        self.verify(row)
        key = str(uuid.uuid4())
        first = self.keyed_decision(self.approver, row, key, 'approve')
        self.assertEqual(first.status_code, 200, first.data)
        second = self.keyed_decision(self.approver, row, key, 'approve', code='')
        self.assertEqual(second.status_code, 200, second.data)
        self.assertEqual(second['Idempotency-Replayed'], 'true')
        self.assertEqual(second.data['result_id'], first.data['result_id'])
        self.assertEqual(Category.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(entity_type='Category').count(), 1)
        self.assertEqual(self.keyed_decision(self.approver, row, key, 'reject', code='').status_code, 409)

    def test_invalid_key_and_failed_mfa_never_create_receipts(self):
        self.assertEqual(self.keyed_submit(self.maker, 'invalid').status_code, 400)
        self.assertEqual(self.keyed_submit(self.maker, str(uuid.uuid4()), code='').status_code, 403)
        self.assertFalse(ApprovalActionReceipt.objects.exists())
        self.assertFalse(Approval.objects.exists())

    def test_receipt_failure_rolls_back_proposal_and_audit(self):
        with patch('crm.business_approvals.record_receipt', side_effect=RuntimeError('Receipt unavailable')):
            with self.assertRaises(RuntimeError):
                self.keyed_submit(self.maker, str(uuid.uuid4()))
        self.assertFalse(Approval.objects.exists())
        self.assertFalse(ApprovalActionReceipt.objects.exists())
        self.assertFalse(AuditLog.objects.filter(entity_type='BusinessApprovalRequest').exists())
