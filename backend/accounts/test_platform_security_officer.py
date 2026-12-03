"""Independent platform control plane authorization tests."""
from datetime import timedelta
from io import StringIO
from unittest.mock import patch

import pyotp
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.management import call_command, CommandError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .mfa_service import cipher
from .models import AuthSession, Organization, StaffInvitation, TotpDevice, User
from .organization_invitation import issue_invitation
from .platform_mfa import SECURITY_SESSION_KEY, SESSION_KEY
from .views import issue_session_tokens


@override_settings(PLATFORM_ADMIN_ENABLED=True, ROOT_ADMIN_ENABLED=False, ACTION_QUOTA_ENABLED=False, PLATFORM_LOGIN_LIMIT_ENABLED=False,
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class PlatformSecurityOfficerTests(TestCase):
    password = 'Officer-Test-Password!9283'

    def setUp(self):
        cache.clear()
        self.officer = User.objects.create_user('officer@example.com', self.password,
            role=User.Role.PLATFORM_SECURITY_OFFICER, is_staff=True)
        self.platform = User.objects.create_user('platform@example.com', self.password,
            role=User.Role.PLATFORM_ADMIN, is_staff=True)
        self.org = Organization.objects.create(name='Test tenant')
        self.admin = User.objects.create_user('admin@example.com', self.password,
            role=User.Role.ADMIN, organization=self.org, crm_permissions=['userManagement'])
        self.seed = pyotp.random_base32()
        TotpDevice.objects.create(user=self.officer, confirmed_at=timezone.now(),
            encrypted_secret=cipher().encrypt(self.seed.encode()).decode())

    def login(self, client=None, url='platform_security:login', **changes):
        client = client or self.client
        data = {'username': self.officer.email, 'password': self.password,
                'otp': pyotp.TOTP(self.seed).now()}
        return client.post(reverse(url), {**data, **changes})

    def test_officer_panel_has_no_provisioning_or_crm_models(self):
        self.assertEqual(self.login().status_code, 302)
        response = self.client.get(reverse('platform_security:index'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Review privileged account containment incidents. Credential replacement requires separate authorization. Unlocking requires a separate independent decision.')
        self.assertEqual(response.context['app_list'], [])
        self.assertIn(SECURITY_SESSION_KEY, self.client.session)
        self.assertNotIn(SESSION_KEY, self.client.session)
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 302)
        self.assertEqual(self.client.get(reverse('admin:index')).status_code, 404)
        self.assertEqual(self.client.post(reverse('platform_admin:accounts_organization_add'),
                                          {'name': 'Forbidden'}).status_code, 302)
        self.assertFalse(Organization.objects.filter(name='Forbidden').exists())
        with self.assertRaises(ValidationError):
            issue_invitation(organization=self.org, email='new@example.com', actor=self.officer)

    def test_other_roles_cannot_sign_into_security_panel(self):
        platform_seed = pyotp.random_base32()
        TotpDevice.objects.create(user=self.platform, confirmed_at=timezone.now(),
            encrypted_secret=cipher().encrypt(platform_seed.encode()).decode())
        self.assertEqual(self.login(username=self.platform.email, otp=pyotp.TOTP(platform_seed).now()).status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.client.force_login(self.platform)
        self.assertEqual(self.client.get(reverse('platform_security:index')).status_code, 302)
        self.client.force_login(self.admin)
        self.assertEqual(self.client.get(reverse('platform_security:index')).status_code, 302)
        self.assertEqual(self.login(Client(), url='platform_admin:login').status_code, 200)

    def test_password_only_and_totp_replay_denied(self):
        self.assertEqual(self.login(otp='').status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.client.force_login(self.officer)
        self.assertEqual(self.client.get(reverse('platform_security:index')).status_code, 302)
        self.client.logout()
        self.assertEqual(self.login().status_code, 302)
        device = TotpDevice.objects.get(user=self.officer)
        replay = pyotp.TOTP(self.seed).generate_otp(device.last_counter)
        other = Client()
        self.assertEqual(self.login(other, otp=replay).status_code, 200)
        self.assertNotIn('_auth_user_id', other.session)

    def test_revoked_expired_and_locked_session_denied(self):
        self.assertEqual(self.login().status_code, 302)
        sid = self.client.session[SECURITY_SESSION_KEY]
        proof = AuthSession.objects.get(pk=sid)
        proof.revoked_at = timezone.now()
        proof.save(update_fields=['revoked_at'])
        self.assertEqual(self.client.get(reverse('platform_security:index')).status_code, 302)
        proof.revoked_at = None
        proof.expires_at = timezone.now() - timedelta(seconds=1)
        proof.save(update_fields=['revoked_at', 'expires_at'])
        self.assertEqual(self.client.get(reverse('platform_security:index')).status_code, 302)
        proof.expires_at = timezone.now() + timedelta(minutes=1)
        proof.save(update_fields=['expires_at'])
        User.objects.filter(pk=self.officer.pk).update(security_locked_at=timezone.now())
        self.assertEqual(self.client.get(reverse('platform_security:index')).status_code, 302)

    def test_logout_revokes_server_side_proof(self):
        self.assertEqual(self.login().status_code, 302)
        sid = self.client.session[SECURITY_SESSION_KEY]
        response = self.client.post(reverse('platform_security:logout'))
        self.assertIn(response.status_code, (200, 302))
        self.assertIsNotNone(AuthSession.objects.get(pk=sid).revoked_at)
        self.assertEqual(self.client.get(reverse('platform_security:index')).status_code, 302)

    def test_public_login_access_and_refresh_blocked(self):
        api = APIClient()
        response = api.post('/api/auth/login/', {'email': self.officer.email, 'password': self.password}, format='json')
        self.assertEqual(response.status_code, 401)
        access, refresh = issue_session_tokens(self.officer, mfa_verified=True)
        api.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertEqual(api.get('/api/auth/me/').status_code, 401)
        api.credentials()
        self.assertEqual(api.post('/api/auth/refresh/', {'refresh': refresh}, format='json').status_code, 401)

    @override_settings(ACTION_STEP_UP_REQUIRED=False)
    @override_settings(STAFF_INVITATION_URL="https://example.com/staff/activate/")
    def test_tenant_admin_cannot_invite_or_promote_officer(self):
        api = APIClient()
        api.force_authenticate(self.admin)
        role = User.Role.PLATFORM_SECURITY_OFFICER
        result = api.post('/api/auth/staff-invitations/', {'name': 'Forbidden Officer',
            'email': 'forbidden@example.com', 'role': role, 'permissions': []}, format='json')
        self.assertEqual(result.status_code, 400, result.data)
        self.assertFalse(StaffInvitation.objects.exists())
        staff = User.objects.create_user('staff@example.com', self.password, role=User.Role.MANAGEMENT,
                                         organization=self.org)
        result = api.patch(f'/api/auth/staff/{staff.pk}/', {'role': role}, format='json')
        self.assertIn(result.status_code, (400, 403), result.data)
        staff.refresh_from_db()
        self.assertEqual(staff.role, User.Role.MANAGEMENT)

    def test_operator_creation_and_initial_enrollment_only(self):
        email = 'new-officer@example.com'
        module = 'accounts.management.commands.create_platform_security_officer'
        with patch(module + '.sys.stdin.isatty', return_value=True), patch(module + '.sys.stdout.isatty', return_value=True), patch(module + '.getpass', side_effect=[self.password, self.password]):
            call_command('create_platform_security_officer', email=email, stdout=StringIO())
            with self.assertRaises(CommandError):
                call_command('create_platform_security_officer', email=self.admin.email, stdout=StringIO())
        user = User.objects.get(email=email)
        self.assertEqual(user.role, User.Role.PLATFORM_SECURITY_OFFICER)
        self.assertTrue(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertIsNone(user.organization_id)
        self.assertEqual(user.crm_permissions, [])
        seed = pyotp.random_base32()
        module = 'accounts.management.commands.enroll_platform_authenticator'
        with patch(module + '.sys.stdin.isatty', return_value=True), patch(module + '.sys.stdout.isatty', return_value=True), patch(module + '.pyotp.random_base32', return_value=seed), patch(module + '.getpass', side_effect=[self.password, pyotp.TOTP(seed).now()]):
            call_command('enroll_platform_authenticator', email=email, stdout=StringIO())
            with self.assertRaises(CommandError):
                call_command('enroll_platform_authenticator', email=email, stdout=StringIO())
        self.assertIsNotNone(TotpDevice.objects.get(user=user).confirmed_at)

    @override_settings(PLATFORM_ADMIN_ENABLED=False)
    def test_control_plane_disabled(self):
        self.assertEqual(self.client.get(reverse('platform_security:login')).status_code, 404)
        self.assertEqual(self.client.get(reverse('platform_security:index')).status_code, 302)
