from django.contrib.admin.models import LogEntry
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APIClient

from accounts.email_utils import make_email_verification_token
from accounts.models import Organization, User
from accounts.token_service import create_access_token
from accounts.views import persist_refresh_token
from accounts.token_service import create_refresh_token


@override_settings(
    PLATFORM_ADMIN_ENABLED=True,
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

    def test_platform_only_registers_organization_and_can_create(self):
        self.client.force_login(self.platform)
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

    def test_platform_can_login_with_password_only_on_its_own_panel(self):
        response = self.client.post(reverse("platform_admin:login"), {
            "username": self.platform.email, "password": self.password,
            "next": reverse("platform_admin:index"),
        })
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get(reverse("platform_admin:index")).status_code, 200)
        self.client.logout()
        response = self.client.post(reverse("admin:login"), {
            "username": self.platform.email, "password": self.password,
            "next": reverse("admin:index"),
        })
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("_auth_user_id", self.client.session)

    def test_django_panels_are_separate(self):
        self.client.force_login(self.platform)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.client.force_login(self.org_admin)
        self.assertEqual(self.client.get(reverse("platform_admin:index")).status_code, 302)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 302)
        self.client.force_login(self.root)
        self.assertEqual(self.client.get(reverse("admin:index")).status_code, 200)
        self.assertEqual(self.client.get(reverse("platform_admin:index")).status_code, 302)

    @override_settings(PLATFORM_ADMIN_ENABLED=False)
    def test_platform_login_disabled_by_default(self):
        self.assertEqual(self.client.get(reverse("platform_admin:login")).status_code, 404)

    def test_platform_cannot_use_public_jwt_login_or_tokens(self):
        api = APIClient()
        response = api.post("/api/auth/login/", {"email": self.platform.email, "password": self.password}, format="json")
        self.assertEqual(response.status_code, 401)
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {create_access_token(self.platform)}")
        self.assertEqual(api.get("/api/auth/me/").status_code, 401)
        api.credentials()
        refresh = create_refresh_token(self.platform)
        persist_refresh_token(self.platform, refresh)
        self.assertEqual(api.post("/api/auth/refresh/", {"refresh": refresh}, format="json").status_code, 401)

    def test_customer_verification_cannot_reactivate_privileged_account(self):
        self.platform.is_active = False
        self.platform.save(update_fields=["is_active"])
        token = make_email_verification_token(self.platform)
        response = APIClient().post("/api/auth/verify-email/", {"token": token}, format="json")
        self.assertEqual(response.status_code, 400)
        self.platform.refresh_from_db()
        self.assertFalse(self.platform.is_active)
