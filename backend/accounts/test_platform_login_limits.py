"""Integration coverage for real platform login routes and dedicated Redis."""
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
from uuid import uuid4

import pyotp
from django.conf import settings
from django.test import Client, RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from redis.exceptions import ConnectionError

from .action_quotas import redis_client
from .mfa_service import cipher
from .models import AuthSession, TotpDevice, User
from .platform_login_limits import WINDOW_SECONDS, login_keys, reserve_platform_login
from .platform_quotas import platform_quota_snapshot


@override_settings(PLATFORM_ADMIN_ENABLED=True, PLATFORM_LOGIN_LIMIT_ENABLED=True,
                   PLATFORM_LOGIN_ACCOUNT_LIMIT=8, PLATFORM_LOGIN_PEER_LIMIT=30,
                   ACTION_QUOTA_ENABLED=True, PLATFORM_ACTION_QUOTA_LIMIT=25)
class PlatformLoginLimitTests(TestCase):
    password = 'Platform-Test-Password!9283'

    def setUp(self):
        config = override_settings(ACTION_QUOTA_KEY_PREFIX=f'techgear:login-limit-test:{uuid4().hex}')
        config.enable()
        self.addCleanup(config.disable)
        self.prefix = settings.ACTION_QUOTA_KEY_PREFIX
        self.redis = redis_client(settings.ACTION_QUOTA_REDIS_URL)
        self.redis.ping()
        self.addCleanup(self.remove_test_keys)
        self.operator = User.objects.create_user('platform@example.com', self.password,
            role=User.Role.PLATFORM_ADMIN, is_staff=True)
        self.seed = pyotp.random_base32()
        self.device = TotpDevice.objects.create(user=self.operator, confirmed_at=timezone.now(),
            encrypted_secret=cipher().encrypt(self.seed.encode()).decode())
        self.url = reverse('platform_admin:login')
        self.security_url = reverse('platform_security:login')

    def remove_test_keys(self):
        keys = list(self.redis.scan_iter(match=f'{self.prefix}:*'))
        if keys:
            self.redis.delete(*keys)

    def attempt(self, client=None, *, url=None, email=None, password='incorrect', otp='123456', peer='127.0.0.2', **headers):
        return (client if client is not None else self.client).post(url or self.url,
            {'username': self.operator.email if email is None else email, 'password': password, 'otp': otp},
            REMOTE_ADDR=peer, **headers)

    def request(self, email=None, peer='127.0.0.2'):
        return RequestFactory().post(self.url, {'username': self.operator.email if email is None else email}, REMOTE_ADDR=peer)

    def test_eighth_admitted_ninth_blocks_before_authentication(self):
        for _ in range(8):
            self.assertEqual(self.attempt().status_code, 200)
        with patch('django.contrib.auth.forms.authenticate') as authenticate:
            response = self.attempt(password=self.password, otp=pyotp.TOTP(self.seed).now())
        self.assertEqual(response.status_code, 429)
        authenticate.assert_not_called()
        self.assertGreater(int(response['Retry-After']), 0)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertFalse(AuthSession.objects.exists())
        self.device.refresh_from_db()
        self.assertEqual(self.device.last_counter, -1)

    @override_settings(PLATFORM_LOGIN_ACCOUNT_LIMIT=2)
    def test_account_budget_shared_by_panels_browsers_and_normalized_names(self):
        self.assertEqual(self.attempt(Client(), email=' PLATFORM@EXAMPLE.COM ', peer='127.0.0.10').status_code, 200)
        self.assertEqual(self.attempt(Client(), url=self.security_url, peer='127.0.0.11').status_code, 200)
        self.assertEqual(self.attempt(Client(), peer='127.0.0.12').status_code, 429)

    @override_settings(PLATFORM_LOGIN_PEER_LIMIT=3)
    def test_peer_limit_blocks_rotating_names_and_spoofed_forwarded_headers(self):
        for i in range(3):
            self.assertEqual(self.attempt(Client(), email=f'unknown{i}@example.com',
                HTTP_X_FORWARDED_FOR=f'198.51.100.{i+1}').status_code, 200)
        self.assertEqual(self.attempt(Client(), HTTP_X_FORWARDED_FOR='203.0.113.1').status_code, 429)
        self.assertEqual(self.attempt(Client(), peer='127.0.0.3', password=self.password,
            otp=pyotp.TOTP(self.seed).now()).status_code, 302)

    def test_ipv6_prefix_and_ipv4_mapped_address_normalization(self):
        self.assertEqual(login_keys(self.request(peer='2001:db8:1:2::1'))[1],
                         login_keys(self.request(peer='2001:db8:1:2::99'))[1])
        self.assertNotEqual(login_keys(self.request(peer='2001:db8:1:2::1'))[1],
                            login_keys(self.request(peer='2001:db8:1:3::1'))[1])
        self.assertEqual(login_keys(self.request(peer='::ffff:127.0.0.2'))[1],
                         login_keys(self.request(peer='127.0.0.2'))[1])

    @override_settings(PLATFORM_LOGIN_ACCOUNT_LIMIT=2)
    def test_success_counts_but_existing_session_is_not_revoked(self):
        self.assertEqual(self.attempt(password=self.password, otp=pyotp.TOTP(self.seed).now()).status_code, 302)
        self.assertEqual(self.attempt(Client()).status_code, 200)
        self.assertEqual(self.attempt(Client()).status_code, 429)
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 200)
        self.assertEqual(AuthSession.objects.filter(revoked_at__isnull=True).count(), 1)
        self.assertEqual(platform_quota_snapshot(self.operator.pk)['used'], 0)
        self.assertIn(self.client.post(reverse('platform_admin:logout')).status_code, (200, 302))
        self.assertFalse(AuthSession.objects.filter(revoked_at__isnull=True).exists())

    @override_settings(PLATFORM_LOGIN_ACCOUNT_LIMIT=1)
    def test_rolling_expiry_allows_new_attempt(self):
        self.assertEqual(self.attempt().status_code, 200)
        self.assertEqual(self.attempt().status_code, 429)
        seconds, microseconds = self.redis.time()
        aged = seconds*1000 + microseconds//1000 - WINDOW_SECONDS*1000 - 1000
        for key in login_keys(self.request()):
            self.redis.zadd(key, {member: aged for member in self.redis.zrange(key, 0, -1)})
        self.assertEqual(self.attempt(password=self.password, otp=pyotp.TOTP(self.seed).now()).status_code, 302)

    def test_atomic_concurrent_attempts(self):
        def reserve(_):
            response = reserve_platform_login(self.request())
            return response is None
        with ThreadPoolExecutor(max_workers=12) as pool:
            admitted = list(pool.map(reserve, range(24)))
        self.assertEqual(sum(admitted), 8)
        self.assertEqual([self.redis.zcard(k) for k in login_keys(self.request())], [8, 8])

    def test_redis_outage_fails_closed_but_get_and_existing_session_work(self):
        self.assertEqual(self.attempt(password=self.password, otp=pyotp.TOTP(self.seed).now()).status_code, 302)
        with patch('accounts.platform_login_limits.redis_client', side_effect=ConnectionError('test outage')):
            self.assertEqual(self.attempt(Client(), url=self.security_url).status_code, 503)
            self.assertEqual(Client().get(self.url).status_code, 200)
            self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 200)
        self.assertEqual(AuthSession.objects.filter(revoked_at__isnull=True).count(), 1)

    def test_csrf_and_disabled_panel_do_not_charge_attempts(self):
        strict = Client(enforce_csrf_checks=True)
        self.assertEqual(self.attempt(strict).status_code, 403)
        with override_settings(PLATFORM_ADMIN_ENABLED=False):
            self.assertEqual(self.attempt(Client()).status_code, 404)
        self.assertEqual([self.redis.zcard(k) for k in login_keys(self.request())], [0, 0])

    def test_invalid_otp_limit_still_enforced_with_remaining_login_budget(self):
        totp = pyotp.TOTP(self.seed)
        counter = int(timezone.now().timestamp()) // 30
        codes = {totp.generate_otp(step) for step in range(counter-2, counter+3)}
        wrong = next(f'{i:06d}' for i in range(100) if f'{i:06d}' not in codes)
        for _ in range(5):
            self.assertEqual(self.attempt(password=self.password, otp=wrong).status_code, 200)
        self.assertEqual(self.attempt(password=self.password, otp=totp.now()).status_code, 200)
        self.device.refresh_from_db()
        self.assertEqual(self.device.failure_count, 5)
        self.assertFalse(AuthSession.objects.exists())
        self.assertEqual(self.redis.zcard(login_keys(self.request())[0]), 6)
