"""Platform write quotas with dedicated local Redis and real Django panel routes."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from unittest.mock import patch
from uuid import uuid4

from django.conf import settings
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from redis.exceptions import ConnectionError

from .action_quotas import quota_snapshot, redis_client
from .models import AuthSession, Organization, PrivilegedAccountIncident
from .platform_mfa import SESSION_KEY
from .platform_quotas import platform_quota_snapshot
from . import test_privileged_incidents as fixtures


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=True,
                   PLATFORM_ACTION_QUOTA_LIMIT=25,
                   EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class PlatformActionQuotaTests(TestCase):
    password = fixtures.PrivilegedIncidentTests.password
    fresh_code = fixtures.PrivilegedIncidentTests.fresh_code
    lock = fixtures.PrivilegedIncidentTests.lock

    def setUp(self):
        config = override_settings(ACTION_QUOTA_KEY_PREFIX=f'techgear:platform-quota-test:{uuid4().hex}')
        config.enable()
        self.addCleanup(config.disable)
        self.prefix = settings.ACTION_QUOTA_KEY_PREFIX
        self.redis = redis_client(settings.ACTION_QUOTA_REDIS_URL)
        self.redis.ping()
        self.addCleanup(self.remove_test_keys)
        fixtures.PrivilegedIncidentTests.setUp(self, isolate_quota=False)
        self.add_url = reverse('platform_admin:accounts_organization_add')
        self.status_url = reverse('platform_admin:action_quota')

    def remove_test_keys(self):
        keys = list(self.redis.scan_iter(match=f'{self.prefix}:*'))
        if keys:
            self.redis.delete(*keys)

    def test_25th_allowed_26th_blocked_across_real_routes(self):
        platform_quota_snapshot(self.platform.pk, cost=24)
        response = self.platform_client.post(self.add_url, {'name': 'Allowed tenant'})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Organization.objects.filter(name='Allowed tenant').exists())
        response = self.lock()
        self.assertEqual(response.status_code, 429)
        self.assertGreater(int(response['Retry-After']), 0)
        self.assertFalse(PrivilegedAccountIncident.objects.exists())
        self.admin.refresh_from_db()
        self.assertIsNone(self.admin.security_locked_at)
        self.assertEqual(self.platform_client.get(self.admin_url).status_code, 200)
        summary = self.platform_client.get(self.status_url).json()
        self.assertEqual((summary['limit'], summary['used'], summary['remaining']), (25, 25, 0))

    def test_separate_operator_and_staff_budgets_real_lock_and_review(self):
        quota_snapshot(self.platform.pk, cost=25)
        quota_snapshot(self.platform.pk, cost=25, emergency=True)
        self.assertEqual(self.lock().status_code, 302)
        incident = PrivilegedAccountIncident.objects.get()
        platform_quota_snapshot(self.platform.pk, cost=24)
        self.assertEqual(self.officer_client.post(self.officer_url, {
            'target': incident.pk, 'action': 'REVIEW', 'note': 'Independent evidence confirmed',
            'otp': self.fresh_code(self.officer),
        }).status_code, 302)
        incident.refresh_from_db()
        self.assertEqual(incident.status, 'REVIEW_CONFIRMED')
        self.assertEqual(platform_quota_snapshot(self.officer.pk)['used'], 1)
        self.assertEqual(platform_quota_snapshot(self.platform.pk)['used'], 25)
        self.assertEqual(quota_snapshot(self.platform.pk)['used'], 25)
        self.assertEqual(quota_snapshot(self.platform.pk, emergency=True)['used'], 25)

    def test_new_browser_session_cannot_reset_operator_budget(self):
        platform_quota_snapshot(self.platform.pk, cost=25)
        another = Client()
        another.force_login(self.platform)
        proof = AuthSession.objects.create(user=self.platform, mfa_verified_at=timezone.now(),
                                           expires_at=timezone.now()+timedelta(minutes=30))
        session = another.session
        session[SESSION_KEY] = str(proof.pk)
        session.save()
        self.assertEqual(another.get(self.status_url).json()['used'], 25)
        self.assertEqual(another.post(self.add_url, {'name':'Denied'}, HTTP_X_EMERGENCY='true').status_code, 429)
        self.assertFalse(Organization.objects.filter(name='Denied').exists())

    def test_security_officer_exhaustion_blocks_independent_review(self):
        self.assertEqual(self.lock().status_code, 302)
        incident = PrivilegedAccountIncident.objects.get()
        platform_quota_snapshot(self.officer.pk, cost=25)
        response = self.officer_client.post(self.officer_url, {
            'target': incident.pk, 'action': 'REVIEW', 'note': 'Independent evidence confirmed',
            'otp': self.fresh_code(self.officer),
        })
        self.assertEqual(response.status_code, 429)
        incident.refresh_from_db()
        self.assertIsNone(incident.reviewed_by_id)
        self.assertEqual(self.officer_client.get(self.officer_url).status_code, 200)

    def test_invalid_action_mfa_counts_but_cannot_modify_account(self):
        self.assertEqual(self.lock(otp='').status_code, 400)
        self.assertFalse(PrivilegedAccountIncident.objects.exists())
        self.assertEqual(platform_quota_snapshot(self.platform.pk)['used'], 1)
        self.assertEqual(self.lock().status_code, 302)
        self.assertEqual(platform_quota_snapshot(self.platform.pk)['used'], 2)

    def test_no_valid_platform_session_or_wrong_panel_does_not_charge(self):
        self.assertEqual(self.platform_client.post(self.officer_url, {}).status_code, 302)
        self.assertEqual(self.officer_client.post(self.add_url, {'name':'Denied'}).status_code, 302)
        AuthSession.objects.filter(pk=self.platform_client.session[SESSION_KEY]).update(revoked_at=timezone.now())
        self.assertEqual(self.platform_client.post(self.add_url, {'name':'Denied'}).status_code, 302)
        self.assertEqual(platform_quota_snapshot(self.platform.pk)['used'], 0)
        self.assertEqual(platform_quota_snapshot(self.officer.pk)['used'], 0)
        self.assertFalse(Organization.objects.filter(name='Denied').exists())

    def test_csrf_rejection_precedes_reservation(self):
        browser = Client(enforce_csrf_checks=True)
        browser.force_login(self.platform)
        session = browser.session
        session[SESSION_KEY] = self.platform_client.session[SESSION_KEY]
        session.save()
        self.assertEqual(browser.post(self.add_url, {'name':'Denied'}).status_code, 403)
        self.assertEqual(platform_quota_snapshot(self.platform.pk)['used'], 0)
        self.assertFalse(Organization.objects.filter(name='Denied').exists())

    def test_redis_failure_blocks_writes_but_not_reads_or_logout(self):
        sid = self.platform_client.session[SESSION_KEY]
        with patch('accounts.platform_quotas.redis_client') as mocked:
            mocked.return_value.eval.side_effect = ConnectionError('test outage')
            self.assertEqual(self.lock().status_code, 503)
            self.assertEqual(self.platform_client.get(self.status_url).status_code, 503)
            self.assertEqual(self.platform_client.get(self.admin_url).status_code, 200)
            self.assertIn(self.platform_client.post(reverse('platform_admin:logout')).status_code, (200, 302))
        self.assertIsNotNone(AuthSession.objects.get(pk=sid).revoked_at)
        self.assertFalse(PrivilegedAccountIncident.objects.exists())

    def test_atomic_concurrent_reservations(self):
        operator_id = self.platform.pk
        with ThreadPoolExecutor(max_workers=8) as workers:
            results = list(workers.map(lambda _: platform_quota_snapshot(operator_id, cost=1), range(40)))
        self.assertEqual(sum(r['allowed'] for r in results), 25)
        self.assertEqual(platform_quota_snapshot(operator_id)['used'], 25)

    def test_rolling_expiry_and_logout_when_exhausted(self):
        platform_quota_snapshot(self.platform.pk, cost=25)
        seconds, micros = self.redis.time()
        old_score = seconds * 1000 + micros // 1000 - 3601000
        prefix = f'{self.prefix}:{{platform:{self.platform.pk}}}'
        for suffix in ('total','action:all'):
            key = f'{prefix}:{suffix}'
            members = self.redis.zrange(key, 0, -1)
            self.redis.zadd(key, {member: old_score for member in members})
        self.assertEqual(platform_quota_snapshot(self.platform.pk)['used'], 0)
        self.assertTrue(platform_quota_snapshot(self.platform.pk, cost=25)['allowed'])
        sid = self.platform_client.session[SESSION_KEY]
        self.assertIn(self.platform_client.post(reverse('platform_admin:logout')).status_code, (200,302))
        self.assertIsNotNone(AuthSession.objects.get(pk=sid).revoked_at)
