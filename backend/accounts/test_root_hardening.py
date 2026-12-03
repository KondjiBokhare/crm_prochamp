from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pyotp
from django.core.management import call_command, CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .admin_sites import ROOT_SESSION_KEY
from .mfa_service import cipher, digest, password_digest
from .models import AuthSession, MfaLoginChallenge, Organization, TotpDevice, User
from .platform_mfa import SESSION_KEY, SECURITY_SESSION_KEY
from .views import issue_session_tokens


@override_settings(ROOT_ADMIN_ENABLED=True, PLATFORM_ADMIN_ENABLED=True,
                   ACTION_QUOTA_ENABLED=False, PLATFORM_LOGIN_LIMIT_ENABLED=False)
class RootHardeningTests(TestCase):
    password = 'Private-Test-Root-Password!9283'

    def setUp(self):
        self.root = User.objects.create_superuser('root@example.com', self.password)
        self.platform = User.objects.create_user('platform@example.com', self.password,
            role=User.Role.PLATFORM_ADMIN, is_staff=True)
        self.seed = pyotp.random_base32()
        self.device = TotpDevice.objects.create(user=self.root, confirmed_at=timezone.now(),
            encrypted_secret=cipher().encrypt(self.seed.encode()).decode())
        self.login_url = reverse('admin:login')
        self.index = reverse('admin:index')

    def login(self, client=None, **changes):
        return (client if client is not None else self.client).post(self.login_url,
            {'username': self.root.email, 'password': self.password,
             'otp': pyotp.TOTP(self.seed).now(), **changes})

    @override_settings(ROOT_ADMIN_ENABLED=False)
    def test_default_disabled_even_for_existing_root_session(self):
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(self.index).status_code, 404)
        self.assertEqual(self.client.get(self.login_url).status_code, 404)
        self.assertEqual(self.login().status_code, 404)
        self.assertEqual(self.client.get('/admin/accounts/user/').status_code, 404)

    def test_password_only_and_legacy_django_session_denied(self):
        self.assertEqual(self.login(otp='').status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(self.index).status_code, 302)
        self.assertNotIn(ROOT_SESSION_KEY, self.client.session)

    def test_valid_mfa_is_status_only_and_separate(self):
        self.assertEqual(self.login().status_code, 302)
        response = self.client.get(self.index)
        self.assertContains(response, 'Restricted root maintenance')
        proof = AuthSession.objects.get(pk=self.client.session[ROOT_SESSION_KEY])
        self.assertEqual(proof.expires_at - proof.mfa_verified_at, timedelta(minutes=10))
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertNotIn(SECURITY_SESSION_KEY, self.client.session)
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 302)
        self.assertEqual(self.client.get(reverse('platform_security:index')).status_code, 302)
        self.assertEqual(self.client.post(self.index).status_code, 405)
        self.assertEqual(self.client.get('/admin/accounts/user/').status_code, 404)
        self.assertEqual(self.client.post('/admin/accounts/organization/add/', {'name': 'Denied'}).status_code, 404)
        self.assertEqual(self.client.get('/admin/password_change/').status_code, 404)
        self.assertFalse(Organization.objects.filter(name='Denied').exists())

    def test_replay_expiry_and_revocation(self):
        self.assertEqual(self.login().status_code, 302)
        self.device.refresh_from_db()
        replay = pyotp.TOTP(self.seed).generate_otp(self.device.last_counter)
        self.assertEqual(self.login(Client(), otp=replay).status_code, 200)
        proof = AuthSession.objects.get(pk=self.client.session[ROOT_SESSION_KEY])
        AuthSession.objects.filter(pk=proof.pk).update(expires_at=timezone.now())
        self.assertEqual(self.client.get(self.index).status_code, 302)
        AuthSession.objects.filter(pk=proof.pk).update(expires_at=timezone.now()+timedelta(minutes=5), revoked_at=timezone.now())
        self.assertEqual(self.client.get(self.index).status_code, 302)

    def test_logout_revokes_proof(self):
        self.assertEqual(self.login().status_code, 302)
        sid = self.client.session[ROOT_SESSION_KEY]
        self.assertIn(self.client.post(reverse('admin:logout')).status_code, (200, 302))
        self.assertIsNotNone(AuthSession.objects.get(pk=sid).revoked_at)
        self.assertNotIn(ROOT_SESSION_KEY, self.client.session)

    def test_wrong_role_and_locked_root_denied(self):
        self.assertEqual(self.login(username=self.platform.email).status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(self.login().status_code, 302)
        User.objects.filter(pk=self.root.pk).update(security_locked_at=timezone.now())
        self.assertEqual(self.client.get(self.index).status_code, 302)
        self.assertEqual(self.login(Client()).status_code, 200)

    def test_public_login_legacy_tokens_and_challenge_denied(self):
        api = APIClient()
        self.assertEqual(api.post('/api/auth/login/', {'email':self.root.email, 'password':self.password}, format='json').status_code, 401)
        access, refresh = issue_session_tokens(self.root, mfa_verified=True)
        api.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        for url in ('/api/auth/me/', '/api/auth/organizations/', '/api/crm/audit-logs/'):
            self.assertEqual(api.get(url).status_code, 401)
        api.credentials()
        self.assertEqual(api.post('/api/auth/refresh/', {'refresh':refresh}, format='json').status_code, 401)
        raw = 'legacy-root-login-challenge'
        MfaLoginChallenge.objects.create(user=self.root, token_digest=digest(raw), password_digest=password_digest(self.root), expires_at=timezone.now()+timedelta(minutes=5))
        self.assertEqual(api.post('/api/auth/mfa/verify/', {'challenge':raw, 'code':pyotp.TOTP(self.seed).now()}, format='json').status_code, 401)

    def test_csrf_and_login_reservation_before_authentication(self):
        from django.http import HttpResponse
        with patch('accounts.platform_login_limits.reserve_platform_login', return_value=HttpResponse(status=429)) as reserve:
            self.assertEqual(self.login(Client(enforce_csrf_checks=True)).status_code, 403)
            reserve.assert_not_called()
            self.assertEqual(self.login().status_code, 429)
            reserve.assert_called_once()
        self.assertFalse(AuthSession.objects.exists())

    def test_console_initial_enrollment_only(self):
        module = 'accounts.management.commands.enroll_platform_authenticator'
        root = User.objects.create_superuser('new-root@example.com', self.password)
        seed = pyotp.random_base32()
        output = StringIO()
        with patch(module+'.sys.stdin.isatty', return_value=True), patch(module+'.sys.stdout.isatty', return_value=True), patch(module+'.pyotp.random_base32', return_value=seed), patch(module+'.getpass', side_effect=[self.password, pyotp.TOTP(seed).now()]):
            call_command('enroll_root_authenticator', email=root.email, stdout=output)
            with self.assertRaises(CommandError):
                call_command('enroll_root_authenticator', email=root.email, stdout=output)
            with self.assertRaises(CommandError):
                call_command('enroll_root_authenticator', email=self.platform.email, stdout=output)
        self.assertTrue(TotpDevice.objects.filter(user=root, confirmed_at__isnull=False).exists())
        with patch(module+'.sys.stdin.isatty', return_value=False):
            with self.assertRaises(CommandError):
                call_command('enroll_root_authenticator', email=self.root.email, stdout=output)

    @override_settings(PRIVATE_ADMIN_IDENTITY_BINDING=True)
    def test_private_root_login_requires_matching_identity_and_current_window(self):
        from types import SimpleNamespace
        from config.private_admin_boundary import IDENTITY_META
        window = SimpleNamespace(identifier='first-window', active=lambda: True)
        with override_settings(ROOT_MAINTENANCE_WINDOW=window):
            payload = {'username': self.root.email, 'password': self.password,
                       'otp': pyotp.TOTP(self.seed).now()}
            self.assertEqual(self.client.post(self.login_url, payload,
                             **{IDENTITY_META: self.platform.email}).status_code, 200)
            self.assertFalse(AuthSession.objects.exists())
            self.assertEqual(self.client.post(self.login_url, payload,
                             **{IDENTITY_META: self.root.email}).status_code, 302)
            self.assertEqual(self.client.session['root_maintenance_window'], 'first-window')
            self.assertEqual(self.client.get(self.index, **{IDENTITY_META: self.root.email}).status_code, 200)
            self.assertEqual(self.client.get(self.index, **{IDENTITY_META: self.platform.email}).status_code, 302)
        with override_settings(ROOT_MAINTENANCE_WINDOW=SimpleNamespace(identifier='second-window', active=lambda: True)):
            self.assertEqual(self.client.get(self.index, **{IDENTITY_META: self.root.email}).status_code, 302)

    @override_settings(PRIVATE_ADMIN_IDENTITY_BINDING=True)
    def test_private_account_binding_helper_denies_missing_or_wrong_identity(self):
        from types import SimpleNamespace
        from .control_plane_identity import gateway_identity_matches
        from config.private_admin_boundary import IDENTITY_META
        for identity in ('', self.root.email):
            self.assertFalse(gateway_identity_matches(SimpleNamespace(META={IDENTITY_META: identity}), self.platform))
        self.assertTrue(gateway_identity_matches(SimpleNamespace(META={IDENTITY_META: self.platform.email}), self.platform))

    @override_settings(PRIVATE_ADMIN_IDENTITY_BINDING=True, PRIVATE_ADMIN_APPROVED_DEVICES=True,
                       PRIVATE_ADMIN_ALLOWED_LOGINS={'operator@example.com', 'other@example.com'},
                       PRIVATE_ADMIN_DEVELOPER_LOGIN='operator@example.com')
    def test_approved_device_account_binding_keeps_explicit_account(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from .control_plane_identity import gateway_identity_matches
        from config.private_admin_boundary import IDENTITY_META
        window = Mock()
        window.active.return_value = True
        with override_settings(ROOT_MAINTENANCE_WINDOW=window, PRIVATE_ADMIN_ACCOUNT_LOGINS={'PLATFORM_ADMIN': self.platform.email,
                                                             'ADMIN': self.root.email}):
            req = SimpleNamespace(META={IDENTITY_META: 'operator@example.com'})
            self.assertTrue(gateway_identity_matches(req, self.platform))
            self.assertTrue(gateway_identity_matches(req, self.root))
            self.assertFalse(gateway_identity_matches(SimpleNamespace(META={IDENTITY_META: 'other@example.com'}), self.root))
            window.active.return_value = False
            self.assertFalse(gateway_identity_matches(req, self.root))
            self.assertFalse(gateway_identity_matches(req, SimpleNamespace(role='PLATFORM_ADMIN', email='wrong@example.com')))
            self.assertFalse(gateway_identity_matches(SimpleNamespace(META={IDENTITY_META: 'unknown@example.com'}), self.root))
            self.assertFalse(gateway_identity_matches(SimpleNamespace(META={}), self.root))
