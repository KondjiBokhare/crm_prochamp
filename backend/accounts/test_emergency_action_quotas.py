"""Dedicated local Redis tests for the emergency reserve and server route boundaries."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import resolve
from redis.exceptions import ConnectionError
from rest_framework.test import APITestCase

from .action_quotas import is_emergency_request, quota_snapshot, redis_client, request_action
from . import test_emergency_lock as fixtures
from . import test_temporary_admin as delegation_fixtures
from .models import AccountSecurityLock, User


class EmergencyRouteTests(SimpleTestCase):
    def test_only_fixed_security_post_routes_use_reserve(self):
        factory = RequestFactory()
        cases = [
            ('POST', '/api/auth/security-locks/1/decision/', True),
            ('POST', '/api/auth/recovery-requests/00000000-0000-0000-0000-000000000001/decision/', True),
            ('POST', '/api/auth/temporary-admin/', True),
            ('GET', '/api/auth/temporary-admin/', False),
            ('GET', '/api/auth/security-locks/', False),
            ('PATCH', '/api/auth/staff/1/', False),
            ('POST', '/api/auth/staff-invitations/', False),
            ('POST', '/api/crm/products/', False),
        ]
        for method, path, expected in cases:
            with self.subTest(method=method, path=path):
                request = factory.generic(method, path, HTTP_X_EMERGENCY='true')
                request.resolver_match = resolve(path)
                self.assertEqual(is_emergency_request(request), expected)
                if expected:
                    self.assertIsNotNone(request_action(request))


@override_settings(ACTION_QUOTA_ENABLED=True, EMERGENCY_ACTION_QUOTA_LIMIT=25,
                   ACTION_STEP_UP_REQUIRED=False, STAFF_TOTP_REQUIRED=True)
class EmergencyActionQuotaTests(APITestCase):
    make_user = fixtures.EmergencyLockTests.make_user
    auth = fixtures.EmergencyLockTests.auth
    decision = fixtures.EmergencyLockTests.decision

    def setUp(self):
        self.prefix = f'techgear:emergency-quota-test:{uuid4().hex}'
        config = override_settings(ACTION_QUOTA_KEY_PREFIX=self.prefix)
        config.enable()
        self.addCleanup(config.disable)
        self.redis = redis_client(settings.ACTION_QUOTA_REDIS_URL)
        self.redis.ping()
        self.addCleanup(self.remove_test_keys)
        fixtures.EmergencyLockTests.setUp(self)

    def remove_test_keys(self):
        keys = list(self.redis.scan_iter(match=f'{self.prefix}:*'))
        if keys:
            self.redis.delete(*keys)

    def test_normal_exhaustion_does_not_block_real_emergency_lock(self):
        self.admin.action_quota_limit = 2
        self.admin.save(update_fields=['action_quota_limit'])
        self.assertTrue(quota_snapshot(self.admin.pk, 'normal', cost=2, user_limit=2)['allowed'])
        response = self.decision(self.admin, 'LOCK')
        self.assertEqual(response.status_code, 200, response.data)
        summary = self.client.get('/api/auth/action-quota/').data
        self.assertEqual((summary['limit'], summary['used'], summary['remaining']), (2, 2, 0))
        self.assertEqual((summary['emergency']['limit'], summary['emergency']['used']), (25, 1))
        response = self.client.patch(f'/api/auth/staff/{self.target.pk}/', {'permissions': []}, format='json', HTTP_X_EMERGENCY='true')
        self.assertEqual(response.status_code, 429, response.data)

    def test_emergency_exhaustion_does_not_charge_or_block_normal(self):
        self.assertTrue(quota_snapshot(self.admin.pk, 'security-lock-decision:create', cost=25, emergency=True)['allowed'])
        response = self.decision(self.admin, 'LOCK')
        self.assertEqual(response.status_code, 429, response.data)
        self.assertGreater(int(response['Retry-After']), 0)
        self.assertFalse(AccountSecurityLock.objects.filter(user=self.target).exists())
        self.assertTrue(quota_snapshot(self.admin.pk, 'normal', cost=1)['allowed'])
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 1)
        self.assertEqual(quota_snapshot(self.admin.pk, emergency=True)['used'], 25)

    def test_emergency_actions_share_one_budget_and_actor_isolation(self):
        self.assertTrue(quota_snapshot(self.admin.pk, 'temporary-admin:create', cost=10, emergency=True)['allowed'])
        self.assertTrue(quota_snapshot(self.admin.pk, 'recovery-decision:create', cost=15, emergency=True)['allowed'])
        self.assertFalse(quota_snapshot(self.admin.pk, 'security-lock-decision:create', cost=1, emergency=True)['allowed'])
        self.assertTrue(quota_snapshot(self.approver.pk, 'recovery-decision:create', cost=1, emergency=True)['allowed'])
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 0)

    def test_concurrent_emergency_attempts_cannot_exceed_limit(self):
        with ThreadPoolExecutor(max_workers=8) as workers:
            results = list(workers.map(lambda _: quota_snapshot(self.admin.pk, 'lock', cost=1, emergency=True), range(40)))
        self.assertEqual(sum(result['allowed'] for result in results), 25)
        self.assertEqual(quota_snapshot(self.admin.pk, emergency=True)['used'], 25)
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 0)

    def test_redis_outage_fails_closed_for_emergency_write(self):
        with patch('accounts.action_quotas.redis_client') as client:
            client.return_value.eval.side_effect = ConnectionError('test outage')
            response = self.decision(self.admin, 'LOCK')
        self.assertEqual(response.status_code, 503, response.data)
        self.target.refresh_from_db()
        self.assertIsNone(self.target.security_locked_at)
        self.assertFalse(AccountSecurityLock.objects.filter(user=self.target).exists())

    def test_reserve_does_not_grant_security_authority_or_mfa_bypass(self):
        self.auth(self.target)
        response = self.client.post(f'/api/auth/security-locks/{self.admin.pk}/decision/', {'decision':'LOCK','note':'Forbidden'}, format='json')
        self.assertEqual(response.status_code, 403, response.data)
        response = self.decision(self.admin, 'LOCK', otp=False)
        self.assertEqual(response.status_code, 403, response.data)
        self.assertFalse(AccountSecurityLock.objects.filter(user=self.target).exists())
        self.assertEqual(quota_snapshot(self.admin.pk, emergency=True)['used'], 1)
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 0)

    def test_expired_emergency_events_pruned_without_resetting_normal(self):
        quota_snapshot(self.admin.pk, 'normal', cost=5)
        quota_snapshot(self.admin.pk, 'old', cost=25, emergency=True)
        seconds, micros = self.redis.time()
        past = seconds * 1000 + micros // 1000 - 3600001
        for key in self.redis.scan_iter(match=f'{self.prefix}:*:emergency:*'):
            members = self.redis.zrange(key, 0, -1)
            self.redis.zadd(key, {member: past for member in members})
        self.assertTrue(quota_snapshot(self.admin.pk, 'old', cost=1, emergency=True)['allowed'])
        self.assertEqual(quota_snapshot(self.admin.pk, emergency=True)['used'], 1)
        self.assertEqual(quota_snapshot(self.admin.pk)['used'], 5)

    def test_customer_cannot_read_reserve(self):
        user = User.objects.create_user('customer@example.com', role='CUSTOMER', organization=self.org)
        self.client.force_authenticate(user)
        self.assertEqual(self.client.get('/api/auth/action-quota/').status_code, 403)


# Exercise the actual delegated lock endpoint with the existing verified grant fixture.
@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=True,
                   EMERGENCY_ACTION_QUOTA_LIMIT=25, STAFF_TOTP_REQUIRED=True,
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class DelegatedEmergencyQuotaTests(APITestCase):
    password = delegation_fixtures.TemporaryAdminTests.password
    code = delegation_fixtures.TemporaryAdminTests.code
    login = delegation_fixtures.TemporaryAdminTests.login
    request = delegation_fixtures.TemporaryAdminTests.request
    decision = delegation_fixtures.TemporaryAdminTests.decision
    auth = delegation_fixtures.TemporaryAdminTests.auth
    activate = delegation_fixtures.TemporaryAdminTests.activate
    lock = delegation_fixtures.TemporaryAdminTests.lock
    remove_test_keys = EmergencyActionQuotaTests.remove_test_keys

    def setUp(self):
        self.prefix = f'techgear:delegation-quota-test:{uuid4().hex}'
        config = override_settings(ACTION_QUOTA_KEY_PREFIX=self.prefix)
        config.enable()
        self.addCleanup(config.disable)
        self.redis = redis_client(settings.ACTION_QUOTA_REDIS_URL)
        self.redis.ping()
        self.addCleanup(self.remove_test_keys)
        delegation_fixtures.TemporaryAdminTests.setUp(self)

    def test_delegated_lock_uses_emergency_reserve_not_normal(self):
        self.activate()
        self.assertTrue(quota_snapshot(self.delegate.pk, 'normal', cost=25)['allowed'])
        response = self.lock()
        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(quota_snapshot(self.delegate.pk)['used'], 25)
        self.assertEqual(quota_snapshot(self.delegate.pk, emergency=True)['used'], 1)
        self.staff.refresh_from_db()
        self.assertIsNotNone(self.staff.security_locked_at)
