"""Targeted integration coverage for critical action risk limits. Requires isolated local Redis."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import pyotp
from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APITestCase

from accounts.action_quotas import quota_snapshot, redis_client, QuotaUnavailable
from accounts.critical_action_limits import is_critical_execution
from accounts.mfa_service import cipher
from accounts.models import Organization, TotpDevice, User
from accounts.views import issue_session_tokens
from .models import BusinessApprovalRequest as Approval, Category, Product


@override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True, CATEGORY_CREATE_APPROVAL_REQUIRED=True,
                   ACTION_QUOTA_ENABLED=True, STAFF_TOTP_REQUIRED=True, CRITICAL_APPROVAL_HOURLY_LIMIT=10)
class CriticalActionLimitTests(APITestCase):
    url = '/api/crm/approvals/products/'

    def setUp(self):
        cache.clear()
        self.prefix = f'techgear:critical-action-test:{uuid4().hex}'
        config = override_settings(ACTION_QUOTA_KEY_PREFIX=self.prefix)
        config.enable()
        self.addCleanup(config.disable)
        self.redis = redis_client(settings.ACTION_QUOTA_REDIS_URL)
        self.redis.ping()
        self.addCleanup(self.remove_test_keys)
        self.org = Organization.objects.create(name='critical action risk limits tenant')
        self.category = Category.objects.create(organization=self.org, name='Hardware', is_active=True)
        self.maker = self.actor('maker', 'MAKER')
        self.reviewer = self.actor('reviewer', 'REVIEWER')
        self.approver = self.actor('approver', 'APPROVER')

    def remove_test_keys(self):
        keys = list(self.redis.scan_iter(match=f'{self.prefix}:*'))
        if keys:
            self.redis.delete(*keys)

    def actor(self, name, stage):
        user = User.objects.create_user(email=f'risk-limit-{name}@example.com', organization=self.org,
            role='OPERATIONS', crm_permissions=['products', 'categories'], approval_authorities={'products': stage})
        secret = pyotp.random_base32()
        TotpDevice.objects.create(user=user, confirmed_at=timezone.now(), encrypted_secret=cipher().encrypt(secret.encode()).decode())
        token, _ = issue_session_tokens(user, mfa_verified=True)
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        return user, client, secret

    def payload(self, count):
        return {'products': [{'name': f'GPU {i}', 'sku': f'RISK-{i}', 'brand': 'Demo',
            'category_id': self.category.pk, 'price': '1000.00', 'stock': 0, 'status': 'Draft'} for i in range(count)]}

    def submit(self, count, actor=None, key=None, code=None):
        actor = actor or self.maker
        return actor[1].post(self.url, {'action': 'BULK_CREATE', 'payload': self.payload(count), 'reason': 'New catalog'},
            format='json', HTTP_IDEMPOTENCY_KEY=str(key or uuid4()),
            HTTP_X_ACTION_OTP=pyotp.TOTP(actor[2]).now() if code is None else code)

    def decide(self, actor, pk, decision, key=None, code=None):
        return actor[1].post(f'{self.url}{pk}/decision/', {'decision': decision, 'note': 'Evidence checked'},
            format='json', HTTP_IDEMPOTENCY_KEY=str(key or uuid4()),
            HTTP_X_ACTION_OTP=pyotp.TOTP(actor[2]).now() if code is None else code)

    def proposal(self, count):
        response = self.submit(count)
        self.assertEqual(response.status_code, 201, response.data)
        return response.data['id']

    def used(self, actor):
        return quota_snapshot(actor[0].pk)['used']

    def test_bulk_debits_each_stage_and_replay_only_charges_request(self):
        pk = self.proposal(3)
        self.assertEqual(self.used(self.maker), 3)
        self.assertEqual(self.decide(self.reviewer, pk, 'verify').status_code, 200)
        self.assertEqual(self.used(self.reviewer), 3)
        key = uuid4()
        response = self.decide(self.approver, pk, 'approve', key=key)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.used(self.approver), 3)
        replay = self.decide(self.approver, pk, 'approve', key=key, code='')
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(self.used(self.approver), 4)
        self.assertEqual(Product.objects.count(), 3)

    def test_bulk_with_insufficient_remaining_budget_is_atomic(self):
        quota_snapshot(self.maker[0].pk, 'another-module', cost=23)
        response = self.submit(3)
        self.assertEqual(response.status_code, 429, response.data)
        self.assertGreater(int(response['Retry-After']), 0)
        self.assertEqual(self.used(self.maker), 24)  # failed attempt, no extra rows charged
        self.assertFalse(Approval.objects.exists())
        self.assertFalse(Product.objects.exists())

    def test_batch_larger_than_hourly_ceiling_must_be_split(self):
        response = self.submit(26)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertIn('Split', str(response.data))
        self.assertFalse(Approval.objects.exists())
        self.assertEqual(self.used(self.maker), 1)

    def test_final_bulk_block_leaves_proposal_pending_and_no_products(self):
        pk = self.proposal(3)
        self.assertEqual(self.decide(self.reviewer, pk, 'verify').status_code, 200)
        quota_snapshot(self.approver[0].pk, 'another-module', cost=23)
        response = self.decide(self.approver, pk, 'approve')
        self.assertEqual(response.status_code, 429, response.data)
        self.assertEqual(Approval.objects.get(pk=pk).status, Approval.Status.PENDING_APPROVAL)
        self.assertFalse(Product.objects.exists())

    def test_rejection_of_bulk_uses_one_attempt_not_all_rows(self):
        pk = self.proposal(5)
        quota_snapshot(self.reviewer[0].pk, 'another-module', cost=24)
        response = self.decide(self.reviewer, pk, 'reject')
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.used(self.reviewer), 25)
        self.assertEqual(Approval.objects.get(pk=pk).status, Approval.Status.REJECTED)

    def test_redis_failure_after_initial_quota_does_not_write(self):
        with patch('accounts.critical_action_limits.quota_snapshot', side_effect=QuotaUnavailable()):
            response = self.submit(2)
        self.assertEqual(response.status_code, 503, response.data)
        self.assertFalse(Approval.objects.exists())
        self.assertEqual(self.used(self.maker), 1)

    @override_settings(CATEGORY_CREATE_APPROVAL_REQUIRED=False)
    def test_legacy_category_batch_shares_normal_budget(self):
        quota_snapshot(self.maker[0].pk, 'another-module', cost=24)
        response = self.maker[1].post('/api/crm/categories/', [{'name': 'A'}, {'name': 'B'}], format='json')
        self.assertEqual(response.status_code, 429, response.data)
        self.assertEqual(Category.objects.count(), 1)

    def test_critical_final_price_approval_blocked_before_mutation(self):
        product = Product.objects.create(organization=self.org, category=self.category, name='GPU', sku='PRICE-RISK',
            brand='Demo', price='1000.00', mrp='1200.00', stock=0, status='Active')
        response = self.maker[1].post(self.url, {'action': 'SET_PRICE', 'payload': {
            'product_id': product.pk, 'expected_updated_at': product.updated_at.isoformat(), 'price': '900.00', 'mrp': '1200.00'},
            'reason': 'Pricing review'}, format='json', HTTP_X_ACTION_OTP=pyotp.TOTP(self.maker[2]).now())
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data['id']
        self.assertEqual(self.decide(self.reviewer, pk, 'verify').status_code, 200)
        quota_snapshot(self.approver[0].pk, cost=10, critical=True)
        response = self.decide(self.approver, pk, 'approve')
        self.assertEqual(response.status_code, 429, response.data)
        self.assertGreater(int(response['Retry-After']), 0)
        product.refresh_from_db()
        self.assertEqual(str(product.price), '1000.00')
        self.assertEqual(Approval.objects.get(pk=pk).status, Approval.Status.PENDING_APPROVAL)
        summary = self.approver[1].get('/api/auth/action-quota/').data
        self.assertEqual((summary['critical']['used'], summary['critical']['remaining']), (10, 0))
        self.assertEqual(summary['used'], 1)

    def test_critical_success_and_replay_do_not_double_charge_critical_bucket(self):
        product = Product.objects.create(organization=self.org, category=self.category, name='GPU', sku='PRICE-RISK',
            brand='Demo', price='1000.00', mrp='1200.00', stock=0, status='Active')
        response = self.maker[1].post(self.url, {'action': 'SET_PRICE', 'payload': {
            'product_id': product.pk, 'expected_updated_at': product.updated_at.isoformat(), 'price': '900.00', 'mrp': '1200.00'},
            'reason': 'Pricing review'}, format='json', HTTP_X_ACTION_OTP=pyotp.TOTP(self.maker[2]).now())
        self.assertEqual(response.status_code, 201, response.data)
        pk = response.data['id']
        self.assertEqual(self.decide(self.reviewer, pk, 'verify').status_code, 200)
        key = uuid4()
        result = self.decide(self.approver, pk, 'approve', key=key)
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(quota_snapshot(self.approver[0].pk, critical=True)['used'], 1)
        replay = self.decide(self.approver, pk, 'approve', key=key, code='')
        self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(quota_snapshot(self.approver[0].pk, critical=True)['used'], 1)
        self.assertEqual(self.used(self.approver), 2)
        product.refresh_from_db()
        self.assertEqual(str(product.price), '900.00')

    def test_lower_staff_limit_applies_to_bulk_and_critical_budget(self):
        User.objects.filter(pk=self.maker[0].pk).update(action_quota_limit=2)
        response = self.submit(3)
        self.assertEqual(response.status_code, 400, response.data)
        self.assertFalse(Approval.objects.exists())
        summary = self.maker[1].get('/api/auth/action-quota/').data
        self.assertEqual(summary['limit'], 2)
        self.assertEqual(summary['critical']['limit'], 2)

    @override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=False)
    def test_legacy_product_batch_cannot_bypass_hourly_budget(self):
        quota_snapshot(self.maker[0].pk, 'another-module', cost=24)
        data = [{'name': f'GPU {i}', 'sku': f'RISK-{i}', 'brand': 'Demo', 'category_name': self.category.name,
                 'price': '1000.00', 'stock': 0, 'status': 'Draft'} for i in range(2)]
        response = self.maker[1].post('/api/crm/products/', data, format='json')
        self.assertEqual(response.status_code, 429, response.data)
        self.assertFalse(Product.objects.exists())

    def test_critical_bucket_atomic_shared_and_separate_from_emergency(self):
        uid = self.approver[0].pk
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(lambda i: quota_snapshot(uid, f'ignored-{i}', cost=1, critical=True), range(20)))
        self.assertEqual(sum(row['allowed'] for row in results), 10)
        self.assertEqual(quota_snapshot(uid, critical=True)['used'], 10)
        self.assertEqual(quota_snapshot(uid)['used'], 0)
        self.assertEqual(quota_snapshot(uid, emergency=True)['used'], 0)
        self.assertTrue(quota_snapshot(self.reviewer[0].pk, cost=1, critical=True)['allowed'])

    def test_probe_never_reserves_and_classification_is_server_owned(self):
        uid = self.maker[0].pk
        self.assertTrue(quota_snapshot(uid, 'test', cost=25, reserve=False)['allowed'])
        self.assertEqual(quota_snapshot(uid)['used'], 0)
        for module, action in [('products', 'SET_PRICE'), ('inventory', 'ADJUST_STOCK'),
                               ('orders', 'CANCEL_PACKED_PAID'), ('returns', 'AUTHORIZE_RETURN_REFUND'), ('coupons', 'CREATE')]:
            self.assertTrue(is_critical_execution(module, action, 'APPROVER', 'approve'))
            self.assertFalse(is_critical_execution(module, action, 'REVIEWER', 'verify'))
            self.assertFalse(is_critical_execution(module, action, 'APPROVER', 'reject'))
        self.assertFalse(is_critical_execution('products', 'CREATE', 'APPROVER', 'approve'))
