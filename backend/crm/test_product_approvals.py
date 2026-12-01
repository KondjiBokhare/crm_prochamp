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

    def submit(self, actor=None, payload=None, code=None, key=None, action="CREATE"):
        actor = actor or self.maker
        headers = {'HTTP_X_ACTION_OTP': pyotp.TOTP(actor[2]).now() if code is None else code}
        if key:
            headers['HTTP_IDEMPOTENCY_KEY'] = str(key)
        return actor[1].post(self.url, {'action': action, 'payload': self.payload() if payload is None else payload,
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

    def existing(self, **changes):
        return Product.objects.create(**dict(dict(organization=self.org, category=self.category, name='Existing GPU',
            sku='TG-EXISTING', brand='Demo', price='5000.00', stock=3, status='Active'), **changes))

    def change_payload(self, product, **changes):
        return dict(product_id=product.pk, expected_updated_at=product.updated_at.isoformat(), **changes)

    def test_product_details_are_only_applied_after_independent_approval(self):
        product = self.existing()
        response = self.submit(action='UPDATE_DETAILS', payload=self.change_payload(product, changes={'name': 'Revised GPU', 'tags': ['gpu']}))
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data['id']
        self.assertEqual(response.data['payload']['before'], {'name': 'Existing GPU', 'tags': []})
        self.assertEqual(self.approver[1].get(self.url).data['count'], 0)
        product.refresh_from_db(); self.assertEqual(product.name, 'Existing GPU')
        self.verify(pk)
        product.refresh_from_db(); self.assertEqual(product.name, 'Existing GPU')
        final = self.decide(self.approver, pk, 'approve')
        self.assertEqual(final.status_code, 200, final.data)
        product.refresh_from_db()
        self.assertEqual((product.name, product.tags, str(product.price), product.stock, product.sku), ('Revised GPU', ['gpu'], '5000.00', 3, 'TG-EXISTING'))
        self.assertEqual(final.data['result_id'], product.pk)
        self.assertEqual(AuditLog.objects.filter(entity_type='Product').count(), 1)

    def test_product_status_applied_only_after_final_approval_and_replayed_safely(self):
        product = self.existing()
        response = self.submit(action='SET_STATUS', payload=self.change_payload(product, status='Inactive'))
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data['id']; self.verify(pk)
        product.refresh_from_db(); self.assertEqual(product.status, 'Active')
        key = uuid.uuid4()
        final = self.decide(self.approver, pk, 'approve', key=key)
        self.assertEqual(final.status_code, 200, final.data)
        repeated = self.decide(self.approver, pk, 'approve', key=key, code='')
        self.assertEqual(repeated.status_code, 200, repeated.data)
        self.assertEqual(repeated['Idempotency-Replayed'], 'true')
        product.refresh_from_db(); self.assertEqual(product.status, 'Inactive')
        self.assertEqual(AuditLog.objects.filter(entity_type='Product').count(), 1)
        self.assertFalse(StockMovement.objects.exists())

    def test_direct_edit_put_patch_and_status_are_blocked(self):
        product = self.existing()
        for actor in (self.maker, self.reviewer, self.approver):
            for method in (actor[1].patch, actor[1].put):
                self.assertEqual(method(f'{self.direct}{product.pk}/', {'name':'Bypass'}, format='json').status_code, 409)
            self.assertEqual(actor[1].patch(f'{self.direct}{product.pk}/status/', {'status':'Inactive'}, format='json').status_code, 409)
        product.refresh_from_db(); self.assertEqual((product.name, product.status), ('Existing GPU','Active'))

    def test_edit_rejects_price_stock_sku_rating_status_and_tenant_injection(self):
        product = self.existing()
        for field,value in [('price','1'),('mrp','1'),('stock',999),('sku','NEW'),('rating',5),('status','Inactive'),('organization_id',self.other.pk)]:
            # Distinct fresh test actor; the shared OTP replay guard is retained.
            actor = self.actor(f'bad-{field}', 'MAKER')
            result = self.submit(actor, action='UPDATE_DETAILS', payload=self.change_payload(product, changes={field:value}))
            self.assertEqual(result.status_code, 400, result.data)
        self.assertFalse(Approval.objects.exists())

    def test_cross_tenant_and_inactive_category_activation_rejected(self):
        foreign_category = Category.objects.create(organization=self.other, name='Foreign')
        foreign = self.existing(organization=self.other, category=foreign_category)
        result = self.submit(action='SET_STATUS', payload=self.change_payload(foreign, status='Inactive'))
        self.assertEqual(result.status_code, 409, result.data)
        category = Category.objects.create(organization=self.org, name='Hidden', is_active=False)
        product = self.existing(category=category, status='Draft')
        actor = self.actor('other-maker','MAKER')
        result = self.submit(actor, action='SET_STATUS', payload=self.change_payload(product, status='Active'))
        self.assertEqual(result.status_code, 409, result.data)
        self.assertFalse(Approval.objects.exists())

    def test_stale_client_version_and_stale_final_snapshot_rejected(self):
        product = self.existing()
        stale = self.change_payload(product, changes={'brand':'New brand'})
        product.stock = 4; product.save(update_fields=['stock','updated_at'])
        result = self.submit(action='UPDATE_DETAILS', payload=stale)
        self.assertEqual(result.status_code, 409, result.data)
        actor = self.actor('fresh-maker','MAKER')
        result = self.submit(actor, action='UPDATE_DETAILS', payload=self.change_payload(product, changes={'brand':'New brand'}))
        self.assertEqual(result.status_code, 201, result.data)
        pk=result.data['id']; self.verify(pk)
        product.name = 'Changed externally'; product.save(update_fields=['name','updated_at'])
        final=self.decide(self.approver, pk, 'approve')
        self.assertEqual(final.status_code, 409, final.data)
        product.refresh_from_db(); self.assertEqual(product.brand, 'Demo')

    def test_duplicate_change_and_final_rejection(self):
        product = self.existing()
        result = self.submit(action='SET_STATUS', payload=self.change_payload(product,status='Inactive'))
        self.assertEqual(result.status_code, 201, result.data)
        actor=self.actor('second-change-maker','MAKER')
        duplicate=self.submit(actor, action='UPDATE_DETAILS', payload=self.change_payload(product,changes={'name':'New'}))
        self.assertEqual(duplicate.status_code,409,duplicate.data)
        pk=result.data['id']; self.verify(pk)
        self.assertEqual(self.decide(self.approver,pk,'reject').status_code,200)
        product.refresh_from_db(); self.assertEqual(product.status,'Active')

    def test_change_audit_failure_rolls_back(self):
        product=self.existing()
        response=self.submit(action='UPDATE_DETAILS',payload=self.change_payload(product,changes={'brand':'New'}))
        self.assertEqual(response.status_code,201,response.data)
        pk=response.data['id'];self.verify(pk)
        with patch('crm.product_approvals.create_audit_log', side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError): self.decide(self.approver,pk,'approve',key=uuid.uuid4())
        product.refresh_from_db();self.assertEqual(product.brand,'Demo')
        self.assertEqual(Approval.objects.get(pk=pk).status,'PENDING_APPROVAL')

    def bulk(self, *products, actor=None, key=None, code=None):
        return self.submit(actor=actor, payload={'products': list(products)}, action='BULK_CREATE', key=key, code=code)

    def test_bulk_three_stages_and_idempotent_final_execution(self):
        first = self.bulk(self.payload(), self.payload(sku='TG-GPU-002', stock=5))
        self.assertEqual(first.status_code, 201, first.data)
        pk = first.data['id']
        self.assertFalse(Product.objects.exists())
        self.assertEqual(self.approver[1].get(self.url).data['count'], 0)
        self.verify(pk)
        self.assertFalse(Product.objects.exists())
        key = uuid.uuid4()
        result = self.decide(self.approver, pk, 'approve', key=key)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['status'], 'APPLIED')
        self.assertIsNone(result.data['result_id'])
        replay = self.decide(self.approver, pk, 'approve', key=key, code='')
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(replay['Idempotency-Replayed'], 'true')
        self.assertEqual(Product.objects.count(), 2)
        self.assertEqual(StockMovement.objects.count(), 2)
        self.assertEqual(AuditLog.objects.filter(entity_type='Product').count(), 2)

    def test_bulk_invalid_rows_rejected_before_any_proposal(self):
        for rows in ([], [self.payload(sku=f'SKU-{i}') for i in range(101)],
                     [self.payload(), self.payload(sku='tg-gpu-001')],
                     [self.payload(), self.payload(sku='other', rating=5)],
                     [self.payload(stock=60000), self.payload(sku='other', stock=60000)],
                     [self.payload(sku=f'BIG-{i}', specs='x'*8000) for i in range(40)]):
            response = self.bulk(*rows)
            self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Approval.objects.exists())
        self.assertFalse(Product.objects.exists())

    def test_bulk_single_pending_sku_collision_both_directions(self):
        self.proposal()
        second_maker = self.actor('bulk-maker-2', 'MAKER')
        self.assertEqual(self.bulk(self.payload(sku='tg-gpu-001'), self.payload(sku='different'), actor=second_maker).status_code, 409)
        third_maker = self.actor('bulk-maker-3', 'MAKER')
        batch = self.bulk(self.payload(sku='new-1'), self.payload(sku='new-2'), actor=third_maker)
        self.assertEqual(batch.status_code, 201, batch.data)
        fourth_maker = self.actor('bulk-maker-4', 'MAKER')
        self.assertEqual(self.submit(fourth_maker, self.payload(sku='NEW-2')).status_code, 409)
        self.assertEqual(Approval.objects.count(), 2)

    def test_bulk_cross_tenant_category_rejected(self):
        foreign = Category.objects.create(organization=self.other, name='Other')
        response = self.bulk(self.payload(), self.payload(sku='other', category_id=foreign.pk))
        self.assertEqual(response.status_code, 409, response.data)
        self.assertFalse(Approval.objects.exists())

    def test_bulk_stale_category_blocks_entire_batch(self):
        response = self.bulk(self.payload(), self.payload(sku='other'))
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data['id']
        self.verify(pk)
        self.category.name = 'Changed'
        self.category.save(update_fields=['name','updated_at'])
        self.assertEqual(self.decide(self.approver, pk, 'approve').status_code, 409)
        self.assertFalse(Product.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    def test_bulk_rejection_leaves_catalogue_unchanged(self):
        response = self.bulk(self.payload(), self.payload(sku='other'))
        self.assertEqual(response.status_code, 201, response.data)
        self.verify(response.data['id'])
        result = self.decide(self.approver, response.data['id'], 'reject')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['status'], 'REJECTED')
        self.assertFalse(Product.objects.exists())

    def test_bulk_late_audit_failure_rolls_back_every_product(self):
        from .product_approvals import create_audit_log
        response = self.bulk(self.payload(), self.payload(sku='other'))
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data['id']
        self.verify(pk)
        def fail_second(*args, **kwargs):
            if Product.objects.count() == 2:
                raise RuntimeError('Second product audit unavailable')
            return create_audit_log(*args, **kwargs)
        with patch('crm.product_approvals.create_audit_log', side_effect=fail_second):
            with self.assertRaises(RuntimeError):
                self.decide(self.approver, pk, 'approve', key=uuid.uuid4())
        self.assertFalse(Product.objects.exists())
        self.assertFalse(StockMovement.objects.exists())
        self.assertFalse(AuditLog.objects.filter(entity_type='Product').exists())
        self.assertEqual(Approval.objects.get(pk=pk).status, 'PENDING_APPROVAL')

    def test_bulk_hourly_record_budget_shared_across_makers(self):
        with patch('crm.product_approvals.BULK_HOURLY_ROWS', 3):
            first = self.bulk(self.payload(), self.payload(sku='two'))
            self.assertEqual(first.status_code, 201, first.data)
            second_maker = self.actor('budget-maker-2', 'MAKER')
            second = self.bulk(self.payload(sku='three'), self.payload(sku='four'), actor=second_maker)
            self.assertEqual(second.status_code, 409, second.data)
            self.assertEqual(Approval.objects.count(), 1)

    def test_bulk_review_and_final_record_budgets(self):
        first = self.bulk(self.payload(), self.payload(sku='two'))
        self.assertEqual(first.status_code, 201, first.data)
        second = self.bulk(self.payload(sku='three'), self.payload(sku='four'), actor=self.actor('budget-maker-2','MAKER'))
        self.assertEqual(second.status_code, 201, second.data)
        self.verify(first.data['id'])
        with patch('crm.product_approvals.BULK_HOURLY_ROWS', 3):
            reviewer2 = self.actor('budget-reviewer-2','REVIEWER')
            self.assertEqual(self.decide(reviewer2, second.data['id'], 'verify').status_code, 409)
        reviewer3 = self.actor('budget-reviewer-3','REVIEWER')
        self.assertEqual(self.decide(reviewer3, second.data['id'], 'verify').status_code, 200)
        self.assertEqual(self.decide(self.approver, first.data['id'], 'approve').status_code, 200)
        with patch('crm.product_approvals.BULK_HOURLY_ROWS', 3):
            approver2 = self.actor('budget-approver-2','APPROVER')
            self.assertEqual(self.decide(approver2, second.data['id'], 'approve').status_code, 409)
        self.assertEqual(Product.objects.count(), 2)
        self.assertEqual(Approval.objects.get(pk=second.data['id']).status, 'PENDING_APPROVAL')

    def test_price_changes_only_after_final_approval_and_replay(self):
        product = self.existing(mrp='6000.00')
        response = self.submit(action='SET_PRICE', payload=self.change_payload(product, price='4500', mrp='6000'))
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data['id']
        self.assertEqual(response.data['payload']['before'], {'price': '5000.00', 'mrp': '6000.00'})
        self.assertEqual(response.data['payload']['changes'], {'price': '4500.00', 'mrp': '6000.00'})
        self.assertEqual(self.approver[1].get(self.url).data['count'], 0)
        product.refresh_from_db(); self.assertEqual(str(product.price), '5000.00')
        self.verify(pk)
        product.refresh_from_db(); self.assertEqual(str(product.price), '5000.00')
        key = uuid.uuid4()
        result = self.decide(self.approver, pk, 'approve', key=key)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['status'], 'APPLIED')
        product.refresh_from_db()
        self.assertEqual((str(product.price), str(product.mrp), product.stock, product.sku), ('4500.00', '6000.00', 3, 'TG-EXISTING'))
        self.assertEqual(self.decide(self.approver, pk, 'approve', key=key, code='')['Idempotency-Replayed'], 'true')
        self.assertEqual(AuditLog.objects.filter(entity_type='Product').count(), 1)
        self.assertFalse(StockMovement.objects.exists())

    def test_price_invalid_fields_values_and_noop(self):
        product = self.existing(mrp='6000.00')
        invalid = [{'price':'0'}, {'price':'-1'}, {'price':'1.001'}, {'price':'10000000000.00'},
                   {'mrp':'4999'}, {'stock':999}, {'sku':'NEW'}, {'discount':100}, {'price':'5000','mrp':'6000'}]
        for index, changes in enumerate(invalid):
            payload = self.change_payload(product, **dict({'price':'5000','mrp':'7000'}, **changes))
            result = self.submit(self.actor(f'price-invalid-{index}', 'MAKER'), action='SET_PRICE', payload=payload)
            self.assertEqual(result.status_code, 400, result.data)
        self.assertFalse(Approval.objects.exists())

    def test_price_can_remove_mrp(self):
        product = self.existing(mrp='6000.00')
        result = self.submit(action='SET_PRICE', payload=self.change_payload(product, price='5000', mrp=None))
        self.assertEqual(result.status_code, 201, result.data)
        pk = result.data['id']; self.verify(pk)
        self.assertEqual(self.decide(self.approver, pk, 'approve').status_code, 200)
        product.refresh_from_db(); self.assertIsNone(product.mrp)

    def test_price_final_rejection_keeps_old_prices(self):
        product = self.existing(mrp='6000.00')
        result = self.submit(action='SET_PRICE', payload=self.change_payload(product, price='4500', mrp='6000'))
        self.assertEqual(result.status_code, 201, result.data)
        pk = result.data['id']; self.verify(pk)
        self.assertEqual(self.decide(self.approver, pk, 'reject').status_code, 200)
        product.refresh_from_db(); self.assertEqual(str(product.price), '5000.00')

    def test_price_stale_snapshot_blocks_approval(self):
        product = self.existing(mrp='6000.00')
        result = self.submit(action='SET_PRICE', payload=self.change_payload(product, price='4500', mrp='6000'))
        self.assertEqual(result.status_code, 201, result.data)
        pk = result.data['id']; self.verify(pk)
        product.price = '4800.00'; product.save(update_fields=['price','updated_at'])
        result = self.decide(self.approver, pk, 'approve')
        self.assertEqual(result.status_code, 409, result.data)
        product.refresh_from_db(); self.assertEqual(str(product.price), '4800.00')

    def test_price_cross_tenant_and_conflicting_live_change(self):
        foreign_category = Category.objects.create(organization=self.other, name='Private category')
        foreign = self.existing(organization=self.other, category=foreign_category)
        result = self.submit(action='SET_PRICE', payload=self.change_payload(foreign, price='4500', mrp=None))
        self.assertEqual(result.status_code, 409, result.data)
        product = self.existing()
        result = self.submit(self.actor('price-maker-2','MAKER'), action='SET_PRICE', payload=self.change_payload(product, price='4500', mrp=None))
        self.assertEqual(result.status_code, 201, result.data)
        duplicate = self.submit(self.actor('price-maker-3','MAKER'), action='SET_STATUS', payload=self.change_payload(product,status='Inactive'))
        self.assertEqual(duplicate.status_code, 409, duplicate.data)

    def test_price_direct_patch_and_put_are_blocked(self):
        product = self.existing()
        for actor in (self.maker, self.reviewer, self.approver):
            for method in (actor[1].patch, actor[1].put):
                response = method(f'{self.direct}{product.pk}/', {'price':'1.00','mrp':'2.00'}, format='json')
                self.assertEqual(response.status_code,409,response.data)
        product.refresh_from_db(); self.assertEqual(str(product.price),'5000.00')
