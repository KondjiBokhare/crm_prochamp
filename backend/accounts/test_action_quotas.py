"""Integration tests require a dedicated local Redis instance, never production."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from redis.exceptions import ConnectionError
from rest_framework.test import APITestCase

from .action_quotas import quota_snapshot, redis_client
from .models import Organization, User


class ActionQuotaTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.prefix = f'techgear:quota-test:{uuid4().hex}'
        self.config = override_settings(ACTION_QUOTA_ENABLED=True, ACTION_QUOTA_KEY_PREFIX=self.prefix)
        self.config.enable()
        self.addCleanup(self.config.disable)
        self.redis = redis_client(settings.ACTION_QUOTA_REDIS_URL)
        self.redis.ping()
        self.addCleanup(self.remove_test_keys)
        org = Organization.objects.create(name='Quota test tenant')
        self.admin = User.objects.create_user(email='quota-admin@example.com', role='ADMIN', organization=org, crm_permissions=['userManagement'])
        self.staff = User.objects.create_user(email='quota-staff@example.com', role='OPERATIONS', organization=org, crm_permissions=['products'])
        self.client.force_authenticate(self.admin)
        self.path = f'/api/auth/staff/{self.staff.pk}/'

    def remove_test_keys(self):
        keys = list(self.redis.scan_iter(match=f'{self.prefix}:*'))
        if keys:
            self.redis.delete(*keys)

    def test_25_allowed_26th_blocked_and_read_still_available(self):
        for _ in range(25):
            response = self.client.patch(self.path, {'permissions': ['products']}, format='json')
            self.assertEqual(response.status_code, 200, response.data)
        response = self.client.patch(self.path, {'permissions': []}, format='json')
        self.assertEqual(response.status_code, 429, response.data)
        self.assertGreater(int(response['Retry-After']), 0)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.crm_permissions, ['products'])
        summary = self.client.get('/api/auth/action-quota/').data
        self.assertEqual((summary['used'], summary['remaining']), (25, 0))
        self.assertEqual(self.client.get('/api/auth/staff/').status_code, 200)

    def test_combined_limit_cannot_be_bypassed_by_switching_actions(self):
        self.assertTrue(quota_snapshot(self.admin.pk, 'first', cost=15)['allowed'])
        self.assertTrue(quota_snapshot(self.admin.pk, 'second', cost=10)['allowed'])
        self.assertFalse(quota_snapshot(self.admin.pk, 'third', cost=1)['allowed'])
        self.assertTrue(quota_snapshot(self.staff.pk, 'first', cost=1)['allowed'])

    @override_settings(ACTION_QUOTA_ACTION_LIMITS={'delete': 10})
    def test_action_specific_limit_and_rejected_cost_not_charged(self):
        self.assertTrue(quota_snapshot(self.admin.pk, 'delete', cost=10)['allowed'])
        self.assertFalse(quota_snapshot(self.admin.pk, 'delete', cost=1)['allowed'])
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 10)
        self.assertTrue(quota_snapshot(self.admin.pk, 'create', cost=1)['allowed'])

    def test_atomic_concurrent_reservations(self):
        with ThreadPoolExecutor(max_workers=8) as workers:
            results = list(workers.map(lambda _: quota_snapshot(self.admin.pk, 'concurrent', cost=1), range(40)))
        self.assertEqual(sum(result['allowed'] for result in results), 25)
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 25)

    def test_expired_events_are_pruned(self):
        self.assertTrue(quota_snapshot(self.admin.pk, 'old', cost=25)['allowed'])
        seconds, micros = self.redis.time()
        past = seconds * 1000 + micros // 1000 - 3600001
        for key in self.redis.scan_iter(match=f'{self.prefix}:*'):
            members = self.redis.zrange(key, 0, -1)
            self.redis.zadd(key, {member: past for member in members})
        self.assertTrue(quota_snapshot(self.admin.pk, 'old', cost=1)['allowed'])
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 1)

    def test_redis_outage_blocks_write_without_mutation(self):
        with patch('accounts.action_quotas.redis_client') as client:
            client.return_value.eval.side_effect = ConnectionError('test outage')
            response = self.client.patch(self.path, {'permissions': []}, format='json')
        self.assertEqual(response.status_code, 503, response.data)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.crm_permissions, ['products'])

    def test_customer_cannot_read_staff_quota(self):
        customer = User.objects.create_user(email='customer@example.com', role='CUSTOMER', organization=self.admin.organization)
        self.client.force_authenticate(customer)
        self.assertEqual(self.client.get('/api/auth/action-quota/').status_code, 403)

    def test_staff_invitation_explicit_throttle_is_covered(self):
        quota_snapshot(self.admin.pk, 'other', cost=25)
        response = self.client.post('/api/auth/staff-invitations/', {'name': 'New staff', 'email': 'new@example.com', 'role': 'OPERATIONS', 'permissions': []}, format='json')
        self.assertEqual(response.status_code, 429, response.data)
