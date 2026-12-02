"""Integration tests require a dedicated local Redis instance, never production."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

import pyotp
from django.conf import settings
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from redis.exceptions import ConnectionError
from rest_framework.test import APITestCase

from .action_quotas import quota_snapshot, redis_client
from .mfa_service import cipher
from .models import Organization, TotpDevice, User
from .views import issue_session_tokens


@override_settings(ACTION_STEP_UP_REQUIRED=True, STAFF_TOTP_REQUIRED=True)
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
        # A real persisted MFA-verified session, rather than bypassing JWT
        # authentication for privileged writes with force_authenticate().
        self.totp = pyotp.TOTP(pyotp.random_base32())
        self.otp_time = timezone.now()
        TotpDevice.objects.create(
            user=self.admin,
            encrypted_secret=cipher().encrypt(self.totp.secret.encode()).decode(),
            confirmed_at=self.otp_time,
        )
        self.admin_access, _ = issue_session_tokens(self.admin, mfa_verified=True)
        self.authenticate_admin()
        self.path = f'/api/auth/staff/{self.staff.pk}/'

    def authenticate_admin(self):
        self.client.force_authenticate(user=None)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + self.admin_access)

    def admin_patch(self, path, data):
        # Advance only the action-MFA clock, not JWT, Redis, or Django's global
        # clock. The quota test can submit 25 distinct TOTP counters without
        # sleeping for 12+ minutes or disabling production replay protection.
        self.otp_time += timedelta(seconds=self.totp.interval)
        code = self.totp.at(self.otp_time)
        with patch('accounts.action_mfa.timezone') as mfa_clock:
            mfa_clock.now.return_value = self.otp_time
            return self.client.patch(path, data, format='json', HTTP_X_ACTION_OTP=code)

    def remove_test_keys(self):
        keys = list(self.redis.scan_iter(match=f'{self.prefix}:*'))
        if keys:
            self.redis.delete(*keys)

    def test_25_allowed_26th_blocked_and_read_still_available(self):
        for _ in range(25):
            response = self.admin_patch(self.path, {'permissions': ['products']})
            self.assertEqual(response.status_code, 200, response.data)
        response = self.admin_patch(self.path, {'permissions': []})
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
            response = self.admin_patch(self.path, {'permissions': []})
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

    def test_admin_can_lower_staff_limit_without_resetting_usage(self):
        self.assertTrue(quota_snapshot(self.staff.pk, 'earlier', cost=7)['allowed'])
        response = self.admin_patch(self.path, {'action_quota_limit': 5})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['action_quota_limit'], 5)
        self.staff.refresh_from_db()
        self.client.force_authenticate(self.staff)
        summary = self.client.get('/api/auth/action-quota/').data
        self.assertEqual((summary['limit'], summary['used'], summary['remaining']), (5, 7, 0))
        self.assertFalse(quota_snapshot(self.staff.pk, 'new', cost=1, user_limit=self.staff.action_quota_limit)['allowed'])
        self.authenticate_admin()
        response = self.admin_patch(self.path, {'action_quota_limit': None})
        self.assertEqual(response.status_code, 200, response.data)
        self.staff.refresh_from_db()
        self.client.force_authenticate(self.staff)
        summary = self.client.get('/api/auth/action-quota/').data
        self.assertEqual((summary['limit'], summary['used'], summary['remaining']), (25, 7, 18))

    def test_limit_validation_and_admin_boundaries(self):
        for value in (0, -1, 26, 2.5, 'invalid'):
            response = self.admin_patch(self.path, {'action_quota_limit': value})
            self.assertEqual(response.status_code, 400, response.data)
        other = Organization.objects.create(name='Other quota tenant')
        foreign = User.objects.create_user(email='foreign-quota@example.com', role='OPERATIONS', organization=other)
        response = self.admin_patch(f'/api/auth/staff/{foreign.pk}/', {'action_quota_limit': 10})
        self.assertEqual(response.status_code, 404)
        response = self.admin_patch(f'/api/auth/staff/{self.admin.pk}/', {'action_quota_limit': 10})
        self.assertIn(response.status_code, (400, 403))
        self.client.force_authenticate(self.staff)
        response = self.client.patch(self.path, {'action_quota_limit': 10}, format='json')
        self.assertEqual(response.status_code, 403)
        self.staff.refresh_from_db()
        self.assertIsNone(self.staff.action_quota_limit)

    def test_missing_mfa_is_charged_without_mutation(self):
        response = self.client.patch(self.path, {'action_quota_limit': 5}, format='json')
        self.assertEqual(response.status_code, 403, response.data)
        self.assertEqual(response.data['code'], 'step_up_required')
        self.staff.refresh_from_db()
        self.assertIsNone(self.staff.action_quota_limit)
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 1)
        response = self.admin_patch(self.path, {'action_quota_limit': 5})
        self.assertEqual(response.status_code, 200, response.data)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.action_quota_limit, 5)
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 2)
        self.assertEqual(quota_snapshot(self.admin.pk, emergency=True)['used'], 0)

    def assert_product_write_attempt_quota(self, expected_status):
        from crm.models import Product

        self.staff.action_quota_limit = 2
        self.staff.save(update_fields=['action_quota_limit'])
        self.client.force_authenticate(self.staff)
        initial_count = Product.objects.filter(organization=self.staff.organization).count()
        # Rejected write attempts must consume quota without creating products.
        for used in (1, 2):
            response = self.client.post('/api/crm/products/', {}, format='json')
            self.assertEqual(response.status_code, expected_status, response.data)
            if expected_status == 409:
                self.assertIn('Product changes require independent approval', str(response.data))
            summary = self.client.get('/api/auth/action-quota/').data
            self.assertEqual((summary['used'], summary['remaining']), (used, 2 - used))
        response = self.client.post('/api/crm/products/', {}, format='json')
        self.assertEqual(response.status_code, 429, response.data)
        self.assertGreater(int(response['Retry-After']), 0)
        summary = self.client.get('/api/auth/action-quota/').data
        self.assertEqual((summary['used'], summary['remaining']), (2, 0))
        self.assertEqual(Product.objects.filter(organization=self.staff.organization).count(), initial_count)

    @override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=False)
    def test_configured_limit_is_enforced_on_real_crm_write(self):
        # Legacy policy: malformed product data reaches serializer validation.
        self.assert_product_write_attempt_quota(400)

    @override_settings(PRODUCT_CREATE_APPROVAL_REQUIRED=True)
    def test_configured_limit_is_enforced_on_approval_guarded_crm_write(self):
        # Secure policy: direct writes conflict with independent approval.
        self.assert_product_write_attempt_quota(409)
