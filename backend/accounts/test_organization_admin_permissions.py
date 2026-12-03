from django.test import override_settings
from .test_mfa_fixtures import VerifiedAdminWrites
from rest_framework.test import APITestCase
from .models import Organization, User


@override_settings(ACTION_STEP_UP_REQUIRED=True, STAFF_TOTP_REQUIRED=True, ACTION_QUOTA_ENABLED=False)
class OrganizationAdminPermissionTests(VerifiedAdminWrites, APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name="Tenant A")
        self.admin = User.objects.create_user(
            email="admin@example.com", role=User.Role.ADMIN,
            organization=self.org,
            crm_permissions=["userManagement", "categories", "products", "orders", "auditLogs"],
        )
        self.staff = User.objects.create_user(
            email="staff@example.com", role=User.Role.OPERATIONS,
            organization=self.org, crm_permissions=["categories"],
        )
        self.authenticate_admin()

    def test_admin_can_list_users_but_not_business_resources(self):
        self.assertEqual(self.client.get("/api/auth/staff/").status_code, 200)
        for path in ("categories/", "products/", "orders/", "notifications/"):
            with self.subTest(path=path):
                self.assertEqual(self.client.get("/api/crm/" + path).status_code, 403)
                self.assertEqual(self.client.post("/api/crm/" + path, {}, format="json").status_code, 403)

    def test_admin_audit_is_read_only(self):
        self.assertEqual(self.client.get("/api/crm/audit-logs/").status_code, 200)
        self.assertEqual(self.client.post("/api/crm/audit-logs/", {}, format="json").status_code, 405)

    def test_admin_cannot_grant_staff_audit_access(self):
        response = self.admin_write("patch", f"/api/auth/staff/{self.staff.pk}/", {"permissions": ["auditLogs"]})
        self.assertEqual(response.status_code, 400)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.crm_permissions, ["categories"])

    def test_staff_can_access_assigned_business_page(self):
        self.client.credentials()
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get("/api/crm/categories/").status_code, 200)
        self.assertEqual(self.client.get("/api/auth/staff/").status_code, 403)

    def test_admin_cannot_grant_administrative_page_to_staff(self):
        response = self.admin_write("patch", f"/api/auth/staff/{self.staff.pk}/", {"permissions": ["userManagement"]})
        self.assertEqual(response.status_code, 400)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.crm_permissions, ["categories"])

    def test_admin_cannot_modify_peer_admin(self):
        peer = User.objects.create_user(email="peer@example.com", role=User.Role.ADMIN, organization=self.org, crm_permissions=["userManagement"])
        response = self.admin_write("patch", f"/api/auth/staff/{peer.pk}/", {"permissions": []})
        self.assertEqual(response.status_code, 403)
        peer.refresh_from_db()
        self.assertEqual(peer.crm_permissions, ["userManagement"])
