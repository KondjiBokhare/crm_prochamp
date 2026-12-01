"""Real PostgreSQL transaction tests. Skipped on SQLite, never production data."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch
import uuid

import pyotp
from django.core.cache import cache
from django.db import close_old_connections, connection, connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.action_mfa import require_action_mfa
from accounts.mfa_service import cipher
from accounts.models import Organization, TotpDevice, User
from accounts.views import issue_session_tokens
from .models import ApprovalActionReceipt, AuditLog, BusinessApprovalRequest as Approval, Category, Product, StockMovement, DiscountCoupon


@skipUnless(connection.vendor == 'postgresql', 'Requires real PostgreSQL row locks')
@override_settings(CATEGORY_CREATE_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False,
                   STAFF_TOTP_REQUIRED=True, ACTION_STEP_UP_REQUIRED=True)
class PostgresApprovalConcurrencyTests(TransactionTestCase):
    url = '/api/crm/approvals/categories/'

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Concurrency tenant')

    def actor(self, name, stage, module='categories'):
        user = User.objects.create_user(email=f'{name}@example.com', organization=self.org,
            role='MARKETING' if module == 'coupons' else 'OPERATIONS', crm_permissions=[module], approval_authorities={module: stage})
        secret = pyotp.random_base32()
        TotpDevice.objects.create(user=user, confirmed_at=timezone.now(),
            encrypted_secret=cipher().encrypt(secret.encode()).decode())
        token, _ = issue_session_tokens(user, mfa_verified=True)
        return token, secret

    def post(self, actor, url, data, key):
        token, secret = actor
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        return client.post(url, data, format='json', HTTP_X_ACTION_OTP=pyotp.TOTP(secret).now(),
                           HTTP_IDEMPOTENCY_KEY=str(key))

    def race(self, calls):
        # Force both requests to reach the action-MFA boundary before either
        # proceeds. Real MFA, row locking, receipt and business code run normally.
        barrier = Barrier(2, timeout=15)

        def synchronized_mfa(*args, **kwargs):
            barrier.wait()
            return require_action_mfa(*args, **kwargs)

        def worker(call):
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '10s'")
                    cursor.execute("SET statement_timeout = '30s'")
                return self.post(*call).status_code
            finally:
                connections.close_all()

        with patch('crm.business_approvals.require_action_mfa', side_effect=synchronized_mfa):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(worker, call) for call in calls]
                return sorted(future.result(timeout=45) for future in futures)

    def test_two_makers_cannot_submit_same_pending_category(self):
        actors = [self.actor('maker-a', 'MAKER'), self.actor('maker-b', 'MAKER')]
        calls = [(actor, self.url, {'payload': {'name': name}, 'reason': 'Concurrent test'}, uuid.uuid4())
                 for actor, name in zip(actors, ['GPU', 'gpu'])]
        self.assertEqual(self.race(calls), [201, 409])
        self.assertEqual(Approval.objects.count(), 1)
        self.assertEqual(ApprovalActionReceipt.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(entity_type='BusinessApprovalRequest').count(), 1)
        self.assertFalse(Category.objects.exists())

    def test_two_approvers_cannot_apply_same_verified_request_twice(self):
        maker = self.actor('maker', 'MAKER')
        reviewer = self.actor('reviewer', 'REVIEWER')
        approvers = [self.actor('approver-a', 'APPROVER'), self.actor('approver-b', 'APPROVER')]
        created = self.post(maker, self.url, {'payload': {'name': 'GPU'}, 'reason': 'Catalog'}, uuid.uuid4())
        self.assertEqual(created.status_code, 201, created.data)
        url = f'{self.url}{created.data["id"]}/decision/'
        verified = self.post(reviewer, url, {'decision': 'verify', 'note': 'Verified'}, uuid.uuid4())
        self.assertEqual(verified.status_code, 200, verified.data)
        calls = [(actor, url, {'decision': 'approve', 'note': 'Approved'}, uuid.uuid4()) for actor in approvers]
        self.assertEqual(self.race(calls), [200, 409])
        self.assertEqual(Approval.objects.get().status, Approval.Status.APPLIED)
        self.assertEqual(Category.objects.count(), 1)
        self.assertEqual(ApprovalActionReceipt.objects.count(), 3)
        self.assertEqual(AuditLog.objects.filter(entity_type='BusinessApprovalRequest').count(), 3)
        self.assertEqual(AuditLog.objects.filter(entity_type='Category').count(), 1)

    @override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True)
    def test_two_makers_cannot_submit_same_product_sku(self):
        url = '/api/crm/approvals/products/'
        category = Category.objects.create(organization=self.org, name='Hardware')
        actors = [self.actor('product-maker-a', 'MAKER', 'products'), self.actor('product-maker-b', 'MAKER', 'products')]
        calls = [(actor, url, {'payload': {'name': 'GPU', 'sku': sku, 'brand': 'Demo',
                    'category_id': category.pk, 'price': '5000', 'stock': 3}, 'reason': 'Concurrent product'}, uuid.uuid4())
                 for actor, sku in zip(actors, ['TG-GPU', 'tg-gpu'])]
        self.assertEqual(self.race(calls), [201, 409])
        self.assertEqual(Approval.objects.filter(module='products').count(), 1)
        self.assertEqual(ApprovalActionReceipt.objects.count(), 1)
        self.assertFalse(Product.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    @override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True)
    def test_two_approvers_cannot_create_same_product_and_opening_stock_twice(self):
        url = '/api/crm/approvals/products/'
        category = Category.objects.create(organization=self.org, name='Hardware')
        maker = self.actor('product-maker', 'MAKER', 'products')
        reviewer = self.actor('product-reviewer', 'REVIEWER', 'products')
        approvers = [self.actor('product-approver-a', 'APPROVER', 'products'), self.actor('product-approver-b', 'APPROVER', 'products')]
        created = self.post(maker, url, {'payload': {'name': 'GPU', 'sku': 'TG-GPU', 'brand': 'Demo',
                            'category_id': category.pk, 'price': '5000', 'stock': 3}, 'reason': 'Catalog'}, uuid.uuid4())
        self.assertEqual(created.status_code, 201, created.data)
        decision_url = f'{url}{created.data["id"]}/decision/'
        verified = self.post(reviewer, decision_url, {'decision': 'verify', 'note': 'Verified'}, uuid.uuid4())
        self.assertEqual(verified.status_code, 200, verified.data)
        calls = [(actor, decision_url, {'decision': 'approve', 'note': 'Approved'}, uuid.uuid4()) for actor in approvers]
        self.assertEqual(self.race(calls), [200, 409])
        self.assertEqual(Approval.objects.get(module='products').status, Approval.Status.APPLIED)
        self.assertEqual(Product.objects.count(), 1)
        self.assertEqual(StockMovement.objects.count(), 1)
        self.assertEqual(StockMovement.objects.get().quantity_delta, 3)
        self.assertEqual(ApprovalActionReceipt.objects.count(), 3)
        self.assertEqual(AuditLog.objects.filter(entity_type='Product').count(), 1)

    @override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True)
    def test_concurrent_single_and_bulk_overlapping_sku(self):
        url = '/api/crm/approvals/products/'
        category = Category.objects.create(organization=self.org, name='Hardware')
        first = self.actor('single-maker', 'MAKER', 'products')
        second = self.actor('bulk-maker', 'MAKER', 'products')
        row = {'name':'GPU', 'sku':'TG-GPU', 'brand':'Demo', 'category_id':category.pk, 'price':'5000'}
        calls = [(first,url,{'payload':row,'reason':'Single'},uuid.uuid4()),
                 (second,url,{'action':'BULK_CREATE','payload':{'products':[dict(row,sku='tg-gpu'),dict(row,sku='NEW')]},'reason':'Bulk'},uuid.uuid4())]
        self.assertEqual(self.race(calls), [201,409])
        self.assertEqual(Approval.objects.count(), 1)
        self.assertFalse(Product.objects.exists())

    @override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True)
    def test_concurrent_bulk_approvals_respect_tenant_record_budget(self):
        url = '/api/crm/approvals/products/'
        category = Category.objects.create(organization=self.org, name='Hardware')
        row = {'name':'GPU', 'brand':'Demo', 'category_id':category.pk, 'price':'5000','stock':2}
        ids = []
        for i in range(2):
            maker = self.actor(f'bulk-maker-{i}', 'MAKER', 'products')
            reviewer = self.actor(f'bulk-reviewer-{i}', 'REVIEWER', 'products')
            response = self.post(maker,url,{'action':'BULK_CREATE','payload':{'products':[dict(row,sku=f'SKU-{i}-{j}') for j in range(2)]},'reason':'Batch'},uuid.uuid4())
            self.assertEqual(response.status_code,201,response.data)
            pk = response.data['id']
            self.assertEqual(self.post(reviewer,f'{url}{pk}/decision/',{'decision':'verify','note':'Checked'},uuid.uuid4()).status_code,200)
            ids.append(pk)
        calls = [(self.actor(f'bulk-approver-{i}','APPROVER','products'),f'{url}{pk}/decision/',{'decision':'approve','note':'Approved'},uuid.uuid4()) for i,pk in enumerate(ids)]
        with patch('crm.product_approvals.BULK_HOURLY_ROWS',3):
            self.assertEqual(self.race(calls), [200,409])
        self.assertEqual(Product.objects.count(),2)
        self.assertEqual(StockMovement.objects.count(),2)
        self.assertEqual(Approval.objects.filter(status='APPLIED').count(),1)

    @override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True)
    def test_concurrent_inventory_makers_cannot_submit_same_product(self):
        url='/api/crm/approvals/inventory/'
        category=Category.objects.create(organization=self.org,name='Hardware')
        product=Product.objects.create(organization=self.org,category=category,name='GPU',sku='GPU',brand='Demo',price=100,stock=20)
        body={'payload':{'product_id':product.pk,'expected_updated_at':product.updated_at.isoformat(),'expected_stock':20,
                         'direction':'ADD','quantity':5,'movement_type':'RESTOCK'},'reason':'Restock'}
        calls=[(self.actor(f'inventory-maker-{i}','MAKER','inventory'),url,body,uuid.uuid4()) for i in range(2)]
        self.assertEqual(self.race(calls),[201,409])
        self.assertEqual(Approval.objects.filter(module='inventory').count(),1)
        product.refresh_from_db();self.assertEqual(product.stock,20)
        self.assertFalse(StockMovement.objects.exists())

    @override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True)
    def test_concurrent_inventory_final_approval_applies_stock_once(self):
        url='/api/crm/approvals/inventory/'
        category=Category.objects.create(organization=self.org,name='Hardware')
        product=Product.objects.create(organization=self.org,category=category,name='GPU',sku='GPU',brand='Demo',price=100,stock=20)
        body={'payload':{'product_id':product.pk,'expected_updated_at':product.updated_at.isoformat(),'expected_stock':20,
                         'direction':'REMOVE','quantity':5,'movement_type':'DAMAGE'},'reason':'Damage'}
        created=self.post(self.actor('inventory-maker','MAKER','inventory'),url,body,uuid.uuid4())
        self.assertEqual(created.status_code,201,created.data)
        decision_url=f'{url}{created.data["id"]}/decision/'
        verified=self.post(self.actor('inventory-reviewer','REVIEWER','inventory'),decision_url,{'decision':'verify','note':'Checked'},uuid.uuid4())
        self.assertEqual(verified.status_code,200,verified.data)
        calls=[(self.actor(f'inventory-approver-{i}','APPROVER','inventory'),decision_url,{'decision':'approve','note':'Approved'},uuid.uuid4()) for i in range(2)]
        self.assertEqual(self.race(calls),[200,409])
        product.refresh_from_db();self.assertEqual(product.stock,15)
        self.assertEqual(StockMovement.objects.count(),1)
        self.assertEqual(StockMovement.objects.get().quantity_delta,-5)
        self.assertEqual(ApprovalActionReceipt.objects.count(),3)


    @override_settings(COUPON_APPROVAL_REQUIRED=True)
    def test_concurrent_coupon_makers_cannot_submit_same_code(self):
        url='/api/crm/approvals/coupons/'
        payload={'name':'Offer','discount_type':'FIXED','value':'100.00','usage_limit':100,'ends_at':(timezone.now()+timedelta(days=5)).isoformat()}
        calls=[(self.actor(f'coupon-maker-{i}','MAKER','coupons'),url,{'action':'CREATE','payload':dict(payload,code=code),'reason':'Marketing'},uuid.uuid4()) for i,code in enumerate(['TECH10','tech10'])]
        self.assertEqual(self.race(calls),[201,409])
        self.assertEqual(Approval.objects.count(),1)
        self.assertFalse(DiscountCoupon.objects.exists())

    @override_settings(COUPON_APPROVAL_REQUIRED=True)
    def test_concurrent_coupon_final_decisions_create_only_once(self):
        url='/api/crm/approvals/coupons/'
        maker=self.actor('coupon-maker','MAKER','coupons')
        reviewer=self.actor('coupon-reviewer','REVIEWER','coupons')
        payload={'name':'Offer','code':'TECH10','discount_type':'FIXED','value':'100.00','usage_limit':100,'ends_at':(timezone.now()+timedelta(days=5)).isoformat()}
        response=self.post(maker,url,{'action':'CREATE','payload':payload,'reason':'Marketing'},uuid.uuid4())
        self.assertEqual(response.status_code,201,response.data)
        decision=f'{url}{response.data["id"]}/decision/'
        self.assertEqual(self.post(reviewer,decision,{'decision':'verify','note':'Checked'},uuid.uuid4()).status_code,200)
        calls=[(self.actor(f'coupon-approver-{i}','APPROVER','coupons'),decision,{'decision':'approve','note':'Approved'},uuid.uuid4()) for i in range(2)]
        self.assertEqual(self.race(calls),[200,409])
        self.assertEqual(DiscountCoupon.objects.count(),1)
        self.assertEqual(AuditLog.objects.filter(entity_type='DiscountCoupon').count(),1)
