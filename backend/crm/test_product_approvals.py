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
from .models import ApprovalActionReceipt, AuditLog, BusinessApprovalRequest as Approval, Category, Product, StockMovement


@override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True, CATEGORY_CREATE_APPROVAL_REQUIRED=True,
                   ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True)
class ProductApprovalTests(APITestCase):
    url = '/api/crm/approvals/products/'
    direct = '/api/crm/products/'

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Product tenant A')
        self.other = Organization.objects.create(name='Product tenant B')
        self.category = Category.objects.create(organization=self.org, name='Hardware', is_active=True)
        self.maker = self.actor('product-maker', 'MAKER')
        self.reviewer = self.actor('product-reviewer', 'REVIEWER')
        self.approver = self.actor('product-approver', 'APPROVER')

    def actor(self, name, stage, org=None, module='products'):
        user = User.objects.create_user(email=f'{name}@example.com', organization=org or self.org,
            role='OPERATIONS', crm_permissions=[module], approval_authorities={module: stage} if stage else {})
        secret = pyotp.random_base32()
        TotpDevice.objects.create(user=user, confirmed_at=timezone.now(), encrypted_secret=cipher().encrypt(secret.encode()).decode())
        token, _ = issue_session_tokens(user, mfa_verified=True)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        return user, client, secret

    def payload(self, **changes):
        return dict({'name': 'Gaming GPU', 'sku': 'TG-GPU-001', 'brand': 'Demo', 'category_id': self.category.pk,
                     'price': '19999.50', 'mrp': '21999.00', 'stock': 4, 'status': 'Active'}, **changes)

    def submit(self, actor=None, payload=None, code=None, key=None):
        actor = actor or self.maker
        headers = {'HTTP_X_ACTION_OTP': pyotp.TOTP(actor[2]).now() if code is None else code}
        if key:
            headers['HTTP_IDEMPOTENCY_KEY'] = str(key)
        return actor[1].post(self.url, {'payload': self.payload() if payload is None else payload,
                                       'reason': 'Catalog expansion'}, format='json', **headers)

    def decide(self, actor, pk, decision, note='Evidence checked', key=None, code=None):
        headers = {'HTTP_X_ACTION_OTP': pyotp.TOTP(actor[2]).now() if code is None else code}
        if key:
            headers['HTTP_IDEMPOTENCY_KEY'] = str(key)
        return actor[1].post(f'{self.url}{pk}/decision/', {'decision': decision, 'note': note}, format='json', **headers)

    def proposal(self):
        response = self.submit()
        self.assertEqual(response.status_code, 201, response.data)
        return response.data['id']

    def verify(self, pk):
        response = self.decide(self.reviewer, pk, 'verify')
        self.assertEqual(response.status_code, 200, response.data)

    def test_three_person_creation_with_stock_and_audit(self):
        pk = self.proposal()
        self.assertFalse(Product.objects.exists())
        self.assertFalse(StockMovement.objects.exists())
        self.assertEqual(self.approver[1].get(self.url).data['count'], 0)
        self.assertEqual(self.decide(self.approver, pk, 'approve').status_code, 404)
        self.verify(pk)
        self.assertFalse(Product.objects.exists())
        self.assertEqual(self.approver[1].get(self.url).data['count'], 1)
        result = self.decide(self.approver, pk, 'approve')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['status'], 'APPLIED')
        product = Product.objects.get(pk=result.data['result_id'], organization=self.org)
        self.assertEqual(str(product.price), '19999.50')
        self.assertEqual(product.stock, 4)
        self.assertEqual(product.category_id, self.category.pk)
        self.assertEqual(product.rating, 0)
        self.assertEqual(product.reviews, 0)
        movement = StockMovement.objects.get(product=product)
        self.assertEqual((movement.stock_before, movement.stock_after, movement.quantity_delta), (0, 4, 4))
        self.assertEqual(AuditLog.objects.filter(entity_type='Product').count(), 1)
        self.assertEqual(AuditLog.objects.filter(entity_type='BusinessApprovalRequest').count(), 3)

    def test_direct_single_and_bulk_creation_blocked(self):
        for actor in (self.maker, self.reviewer, self.approver):
            for payload in (self.payload(), [self.payload()]):
                self.assertEqual(actor[1].post(self.direct, payload, format='json').status_code, 409)
        self.assertFalse(Product.objects.exists())

    def test_review_rejection_does_not_reach_approver(self):
        pk = self.proposal()
        self.assertEqual(self.decide(self.reviewer, pk, 'reject', note=' ').status_code, 400)
        self.assertEqual(self.decide(self.reviewer, pk, 'reject').status_code, 200)
        self.assertEqual(self.approver[1].get(self.url).data['count'], 0)
        self.assertEqual(Approval.objects.get(pk=pk).status, 'REJECTED')
        self.assertFalse(Product.objects.exists())

    def test_final_rejection_does_not_create_product(self):
        pk = self.proposal()
        self.verify(pk)
        self.assertEqual(self.decide(self.approver, pk, 'reject').status_code, 200)
        self.assertFalse(Product.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_cross_tenant_and_wrong_module_are_denied(self):
        foreign = Category.objects.create(organization=self.other, name='Foreign', is_active=True)
        self.assertEqual(self.submit(payload=self.payload(category_id=foreign.pk)).status_code, 409)
        self.assertFalse(Approval.objects.exists())
        pk = self.proposal_from_new_maker()
        foreign_reviewer = self.actor('foreign-reviewer', 'REVIEWER', self.other)
        category_reviewer = self.actor('category-reviewer', 'REVIEWER', module='categories')
        self.assertEqual(foreign_reviewer[1].get(self.url).data['count'], 0)
        self.assertEqual(self.decide(foreign_reviewer, pk, 'verify').status_code, 404)
        self.assertEqual(self.decide(category_reviewer, pk, 'verify').status_code, 403)
        self.assertEqual(self.decide(self.maker, pk, 'verify').status_code, 403)

    def proposal_from_new_maker(self):
        response = self.submit(self.actor('extra-maker', 'MAKER'))
        self.assertEqual(response.status_code, 201, response.data)
        return response.data['id']

    def test_duplicate_sku_is_case_insensitive(self):
        self.proposal()
        actor = self.actor('duplicate-maker', 'MAKER')
        self.assertEqual(self.submit(actor, self.payload(sku='tg-gpu-001')).status_code, 409)
        self.assertEqual(Approval.objects.filter(module='products').count(), 1)

    def test_category_snapshot_and_conflicting_sku_are_revalidated(self):
        pk = self.proposal()
        self.verify(pk)
        self.category.name = 'Renamed hardware'
        self.category.save(update_fields=['name', 'updated_at'])
        self.assertEqual(self.decide(self.approver, pk, 'approve').status_code, 409)
        self.assertFalse(Product.objects.exists())
        self.assertEqual(Approval.objects.get(pk=pk).status, 'PENDING_APPROVAL')

    def test_existing_sku_conflicts_at_final_approval(self):
        pk = self.proposal()
        self.verify(pk)
        Product.objects.create(organization=self.org, category=self.category, name='Existing', sku='tg-gpu-001', brand='Demo', price=1)
        self.assertEqual(self.decide(self.approver, pk, 'approve').status_code, 409)
        self.assertEqual(Product.objects.count(), 1)
        self.assertFalse(StockMovement.objects.exists())

    def test_invalid_payload_cannot_inject_rating_or_other_fields(self):
        for bad in (self.payload(rating=5), self.payload(price='0'), self.payload(mrp='1'),
                    self.payload(stock=100001), self.payload(images=['javascript:alert(1)']),
                    self.payload(organization_id=self.other.pk)):
            self.assertEqual(self.submit(payload=bad).status_code, 400)
        self.assertFalse(Approval.objects.exists())

    def test_revoked_reviewer_authority_blocks_final_approval(self):
        pk = self.proposal()
        self.verify(pk)
        User.objects.filter(pk=self.reviewer[0].pk).update(approval_authorities={})
        self.assertEqual(self.decide(self.approver, pk, 'approve').status_code, 409)
        self.assertFalse(Product.objects.exists())

    def test_idempotency_and_mfa(self):
        key = uuid.uuid4()
        self.assertEqual(self.submit(code='', key=key).status_code, 403)
        first = self.submit(key=key)
        self.assertEqual(first.status_code, 201, first.data)
        replay = self.submit(code='', key=key)
        self.assertEqual(replay.status_code, 201, replay.data)
        self.assertEqual(first.data['id'], replay.data['id'])
        self.assertEqual(replay['Idempotency-Replayed'], 'true')
        self.assertEqual(self.submit(payload=self.payload(price='20000'), key=key).status_code, 409)
        self.verify(first.data['id'])
        final_key = uuid.uuid4()
        final = self.decide(self.approver, first.data['id'], 'approve', key=final_key)
        self.assertEqual(final.status_code, 200, final.data)
        repeat = self.decide(self.approver, first.data['id'], 'approve', key=final_key, code='')
        self.assertEqual(repeat.status_code, 200, repeat.data)
        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(StockMovement.objects.count(), 1)
        self.assertEqual(ApprovalActionReceipt.objects.count(), 2)

    def test_audit_failure_rolls_back_product_and_stock(self):
        pk = self.proposal()
        self.verify(pk)
        with patch('crm.product_approvals.create_audit_log', side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):
                self.decide(self.approver, pk, 'approve', key=uuid.uuid4())
        self.assertFalse(Product.objects.exists())
        self.assertFalse(StockMovement.objects.exists())
        self.assertFalse(ApprovalActionReceipt.objects.exists())
        self.assertEqual(Approval.objects.get(pk=pk).status, 'PENDING_APPROVAL')

    def test_capabilities_and_feature_flag(self):
        for actor, stage in ((self.maker, 'MAKER'), (self.reviewer, 'REVIEWER'), (self.approver, 'APPROVER')):
            expected = {'enabled': True, 'stage': stage}
            if stage == 'MAKER':
                expected['categories'] = [{'id': self.category.pk, 'name': self.category.name, 'active': self.category.is_active}]
            self.assertEqual(actor[1].get(self.url + 'capabilities/').data, expected)
        reader = self.actor('product-reader', None)
        self.assertEqual(reader[1].get(self.url + 'capabilities/').data, {'enabled': True, 'stage': None})
        self.assertEqual(reader[1].get(self.url).status_code, 403)
        with override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=False):
            self.assertEqual(self.maker[1].get(self.url + 'capabilities/').data, {'enabled': False, 'stage': None})
            self.assertEqual(self.maker[1].get(self.url).status_code, 404)

    def test_maker_category_choices_are_tenant_scoped(self):
        Category.objects.create(organization=self.other, name="Private category")
        inactive = Category.objects.create(organization=self.org, name="Inactive category", is_active=False)
        data = self.maker[1].get(self.url + "capabilities/").data
        self.assertEqual({row["id"] for row in data["categories"]}, {self.category.pk, inactive.pk})
        self.assertFalse(next(row["active"] for row in data["categories"] if row["id"] == inactive.pk))
        self.assertNotIn("categories", self.reviewer[1].get(self.url + "capabilities/").data)
