import pyotp
from io import StringIO
from unittest.mock import patch
from django.core.management import call_command, CommandError
from django.utils import timezone
from accounts.mfa_service import cipher
from accounts.models import TotpDevice, AuthSession
from accounts.platform_mfa import SESSION_KEY
from django.contrib.admin.models import LogEntry
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.email_utils import make_email_verification_token
from accounts.models import Organization, User
from accounts.views import issue_session_tokens


@override_settings(
    PLATFORM_ADMIN_ENABLED=True, ROOT_ADMIN_ENABLED=False,
    ACTION_QUOTA_ENABLED=False, PLATFORM_LOGIN_LIMIT_ENABLED=False,
    JWT_SIGNING_KEY="test-only-platform-key-not-for-production-1234567890",
    CACHES={"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}},
)
class PlatformAdminTests(TestCase):
    def setUp(self):
        self.password = "Test-Only-Password!9283"
        self.platform = User.objects.create_user(
            "platform@example.com", self.password,
            role=User.Role.PLATFORM_ADMIN, is_staff=True,
        )
        self.root = User.objects.create_superuser("root@example.com", self.password)
        self.org = Organization.objects.create(name="Existing organization")
        self.org_admin = User.objects.create_user(
            "org-admin@example.com", self.password, role=User.Role.ADMIN,
            organization=self.org, crm_permissions=["userManagement"], is_staff=True,
        )

    def enroll(self):
        self.seed = pyotp.random_base32()
        return TotpDevice.objects.create(user=self.platform, encrypted_secret=cipher().encrypt(self.seed.encode()).decode(), confirmed_at=timezone.now())

    def platform_login(self):
        self.enroll()
        return self.client.post(reverse('platform_admin:login'), {'username': self.platform.email, 'password': self.password, 'otp': pyotp.TOTP(self.seed).now(), 'next': reverse('platform_admin:index')})

    def test_platform_only_registers_organization_and_can_create(self):
        self.assertEqual(self.platform_login().status_code, 302)
        response = self.client.get(reverse("platform_admin:index"))
        self.assertEqual(response.status_code, 200)
        models = response.context["app_list"][0]["models"]
        self.assertEqual({model["object_name"] for model in models}, {"Organization", "OrganizationAdminInvitation"})
        response = self.client.post(reverse("platform_admin:accounts_organization_add"),
                                    {"name": "New tenant"})
        self.assertEqual(response.status_code, 302)
        org = Organization.objects.get(name="New tenant")
        self.assertTrue(LogEntry.objects.filter(user=self.platform, object_id=str(org.pk)).exists())
        change_url = reverse("platform_admin:accounts_organization_change", args=[org.pk])
        self.assertEqual(self.client.post(change_url, {"name": "Unauthorized edit"}).status_code, 403)
        delete_url = reverse("platform_admin:accounts_organization_delete", args=[org.pk])
        self.assertEqual(self.client.post(delete_url, {"post": "yes"}).status_code, 403)
        self.assertEqual(self.client.get("/platform-admin/accounts/user/").status_code, 404)

    def test_platform_requires_mfa_and_cannot_login_on_root_panel(self):
        response = self.client.post(reverse('platform_admin:login'), {'username': self.platform.email, 'password': self.password, 'otp': '123456'})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(self.platform_login().status_code, 302)
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 200)
        self.client.logout()
        response = self.client.post(reverse('admin:login'), {'username': self.platform.email, 'password': self.password})
        self.assertEqual(response.status_code, 404)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_password_only_session_is_not_platform_authorized(self):
        self.client.force_login(self.platform)
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 302)
        self.assertEqual(self.client.post(reverse('platform_admin:accounts_organization_add'), {'name': 'Denied'}).status_code, 302)
        self.assertFalse(Organization.objects.filter(name='Denied').exists())

    def test_totp_replay_and_revoked_session(self):
        self.assertEqual(self.platform_login().status_code, 302)
        sid = self.client.session[SESSION_KEY]
        device = TotpDevice.objects.get(user=self.platform)
        replay = pyotp.TOTP(self.seed).generate_otp(device.last_counter)
        AuthSession.objects.filter(pk=sid).update(revoked_at=timezone.now())
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 302)
        self.client.logout()
        response = self.client.post(reverse('platform_admin:login'), {'username': self.platform.email, 'password': self.password, 'otp': replay})
        self.assertEqual(response.status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_expired_session(self):
        self.assertEqual(self.platform_login().status_code, 302)
        sid = self.client.session[SESSION_KEY]
        AuthSession.objects.filter(pk=sid).update(expires_at=timezone.now())
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 302)

    def test_logout_revokes_session(self):
        self.assertEqual(self.platform_login().status_code, 302)
        sid = self.client.session[SESSION_KEY]
        self.client.post(reverse('platform_admin:logout'))
        self.assertIsNotNone(AuthSession.objects.get(pk=sid).revoked_at)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_enrolled_account_still_requires_otp_and_password(self):
        device = self.enroll()
        url = reverse('platform_admin:login')
        self.assertEqual(self.client.post(url, {'username': self.platform.email, 'password': self.password}).status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)
        self.assertEqual(self.client.post(url, {'username': self.platform.email, 'password': 'incorrect', 'otp': pyotp.TOTP(self.seed).now()}).status_code, 200)
        device.refresh_from_db()
        self.assertEqual(device.last_counter, -1)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_security_locked_account_loses_platform_access(self):
        self.assertEqual(self.platform_login().status_code, 302)
        User.objects.filter(pk=self.platform.pk).update(security_locked_at=timezone.now())
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 302)

    def test_trusted_console_enrollment_and_no_reset(self):
        secret = pyotp.random_base32()
        output = StringIO()
        module = 'accounts.management.commands.enroll_platform_authenticator'
        with patch(module + '.sys.stdin.isatty', return_value=True), patch(module + '.sys.stdout.isatty', return_value=True), patch(module + '.pyotp.random_base32', return_value=secret), patch(module + '.getpass', side_effect=[self.password, pyotp.TOTP(secret).now()]):
            call_command('enroll_platform_authenticator', email=self.platform.email, stdout=output)
            with self.assertRaises(CommandError):
                call_command('enroll_platform_authenticator', email=self.platform.email, stdout=output)
        device = TotpDevice.objects.get(user=self.platform)
        self.assertIsNotNone(device.confirmed_at)
        self.assertNotEqual(device.encrypted_secret, secret)
        self.assertEqual(cipher().decrypt(device.encrypted_secret.encode()).decode(), secret)
        self.assertGreaterEqual(device.last_counter, 0)

    def test_failed_attempt_limit(self):
        device = self.enroll()
        totp = pyotp.TOTP(self.seed)
        counter = int(timezone.now().timestamp()) // 30
        wrong = next(f'{i:06d}' for i in range(100) if f'{i:06d}' not in {totp.generate_otp(step) for step in range(counter-2,counter+3)})
        for _ in range(5):
            self.assertEqual(self.client.post(reverse('platform_admin:login'), {'username': self.platform.email, 'password': self.password, 'otp': wrong}).status_code, 200)
        device.refresh_from_db()
        self.assertEqual(device.failure_count, 5)
        self.assertEqual(self.client.post(reverse('platform_admin:login'), {'username': self.platform.email, 'password': self.password, 'otp': totp.now()}).status_code, 200)
        self.assertNotIn('_auth_user_id', self.client.session)

    def test_django_panels_are_separate(self):
        self.client.force_login(self.platform)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 404)
        self.client.force_login(self.org_admin)
        self.assertEqual(self.client.get(reverse("platform_admin:index")).status_code, 302)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 404)
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 404)
        self.assertEqual(self.client.get(reverse("platform_admin:index")).status_code, 302)

    @override_settings(PLATFORM_ADMIN_ENABLED=False)
    def test_platform_login_disabled_by_default(self):
        self.assertEqual(self.client.get(reverse("platform_admin:login")).status_code, 404)

    def test_platform_cannot_use_public_jwt_login_or_tokens(self):
        api = APIClient()
        response = api.post("/api/auth/login/", {"email": self.platform.email, "password": self.password}, format="json")
        self.assertEqual(response.status_code, 401)
        access, refresh = issue_session_tokens(self.platform)
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {access}")
        self.assertEqual(api.get("/api/auth/me/").status_code, 401)
        api.credentials()
        self.assertEqual(api.post("/api/auth/refresh/", {"refresh": refresh}, format="json").status_code, 401)

    def test_customer_verification_cannot_reactivate_privileged_account(self):
        self.platform.is_active = False
        self.platform.save(update_fields=["is_active"])
        token = make_email_verification_token(self.platform)
        response = APIClient().post("/api/auth/verify-email/", {"token": token}, format="json")
        self.assertEqual(response.status_code, 400)
        self.platform.refresh_from_db()
        self.assertFalse(self.platform.is_active)
