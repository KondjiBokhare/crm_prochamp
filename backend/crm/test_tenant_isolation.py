"""Regression checks for explicit public tenant selection and CRM boundaries."""
from django.core.cache import cache
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.models import Organization, User
from .models import Category, CrmWishlistItem, Customer, Interaction, Product
from .storefront_utils import get_storefront_organization


class TenantIsolationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.a = Organization.objects.create(name="Tenant A")
        self.b = Organization.objects.create(name="Tenant B")
        self.cat_a = Category.objects.create(organization=self.a, name="A category")
        self.cat_b = Category.objects.create(organization=self.b, name="B category")
        self.product_a = self.product(self.a, self.cat_a, "A product", "A-001")
        self.product_b = self.product(self.b, self.cat_b, "B product", "B-001")
        self.staff = User.objects.create_user(
            email="staff@tenant-a.example", role="OPERATIONS", organization=self.a,
            crm_permissions=["products", "categories", "customers", "interactions"],
        )
        self.customer_a = User.objects.create_user(
            email="customer@tenant-a.example", role="CUSTOMER", organization=self.a,
        )
        self.customer_b = User.objects.create_user(
            email="customer@tenant-b.example", role="CUSTOMER", organization=self.b,
        )
        self.directory_a = Customer.objects.create(organization=self.a, first_name="A", email=self.customer_a.email)
        self.directory_b = Customer.objects.create(organization=self.b, first_name="B", email=self.customer_b.email)

    @staticmethod
    def product(organization, category, name, sku):
        return Product.objects.create(organization=organization, category=category, name=name,
                                      sku=sku, brand="Test", price="100.00", stock=5,
                                      status=Product.ProductStatus.ACTIVE)

    def test_missing_or_invalid_configuration_never_picks_another_tenant(self):
        for value in (None, "", "invalid", -1, self.b.pk + 1000):
            with self.subTest(value=value), override_settings(STOREFRONT_ORGANIZATION_ID=value):
                self.assertIsNone(get_storefront_organization())
                for path in ("/api/storefront/products/", "/api/storefront/categories/"):
                    response = self.client.get(path)
                    self.assertEqual(response.status_code, 200, response.data)
                    self.assertEqual(response.data, [])
                with self.assertRaises(CommandError):
                    call_command("sync_storefront_customers")

    def test_public_tenant_is_server_selected_and_cache_is_partitioned(self):
        for org, expected, other in ((self.a, self.product_a, self.b), (self.b, self.product_b, self.a)):
            with override_settings(STOREFRONT_ORGANIZATION_ID=org.pk):
                response = self.client.get("/api/storefront/products/", {"organization_id": other.pk})
                self.assertEqual(response.status_code, 200, response.data)
                self.assertEqual([row["id"] for row in response.data], [expected.pk])
                response = self.client.get("/api/storefront/products/")
                self.assertEqual([row["id"] for row in response.data], [expected.pk])
                response = self.client.get("/api/storefront/categories/")
                self.assertEqual([row["id"] for row in response.data], [expected.category_id])

    def test_public_product_with_foreign_category_is_not_exposed(self):
        self.product(self.a, self.cat_b, "Invalid linked product", "INVALID-001")
        with override_settings(STOREFRONT_ORGANIZATION_ID=self.a.pk):
            response = self.client.get("/api/storefront/products/")
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual([row["id"] for row in response.data], [self.product_a.pk])

    def test_staff_list_and_foreign_object_access(self):
        self.client.force_authenticate(self.staff)
        # Public tenant B must not change the private CRM scope of staff A.
        with override_settings(STOREFRONT_ORGANIZATION_ID=self.b.pk):
            response = self.client.get("/api/crm/products/", {"organization_id": self.b.pk})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual([row["id"] for row in response.data], [self.product_a.pk])
            for path in (f"/api/crm/products/{self.product_b.pk}/", f"/api/crm/customers/{self.directory_b.pk}/"):
                self.assertEqual(self.client.get(path).status_code, 404)
                self.assertEqual(self.client.patch(path, {"name": "Changed"}, format="json").status_code, 404)
            self.assertEqual(self.client.patch(f"/api/crm/categories/{self.cat_b.pk}/status/", {"active": False}, format="json").status_code, 404)
        self.cat_b.refresh_from_db()
        self.assertTrue(self.cat_b.is_active)
        self.product_b.refresh_from_db()
        self.assertEqual(self.product_b.name, "B product")

    def test_staff_cannot_attach_foreign_customer(self):
        self.client.force_authenticate(self.staff)
        interaction = Interaction.objects.create(organization=self.a, customer=self.directory_a,
                                                 created_by=self.staff, interaction_type="CALL",
                                                 subject="Test interaction", interaction_date=timezone.now())
        response = self.client.patch(f"/api/crm/interactions/{interaction.pk}/", {"customer": self.directory_b.pk}, format="json")
        self.assertEqual(response.status_code, 400, response.data)
        interaction.refresh_from_db()
        self.assertEqual(interaction.customer_id, self.directory_a.pk)

    def test_foreign_customer_cannot_access_selected_tenant_cart_wishlist_or_coupon(self):
        self.client.force_authenticate(self.customer_b)
        with override_settings(STOREFRONT_ORGANIZATION_ID=self.a.pk):
            for path in ("/api/storefront/cart/", "/api/storefront/wishlist/"):
                response = self.client.get(path, {"visitor_id": "test-visitor"})
                self.assertEqual(response.status_code, 403, response.data)
            response = self.client.post("/api/storefront/coupons/validate/", {"code": "TEST"}, format="json")
            self.assertEqual(response.status_code, 403, response.data)

    def test_guest_cannot_read_or_overwrite_authenticated_wishlist(self):
        identity = f"customer-{self.customer_a.pk}"
        CrmWishlistItem.objects.create(organization=self.a, visitor_id=identity, product=self.product_a)
        with override_settings(STOREFRONT_ORGANIZATION_ID=self.a.pk):
            response = self.client.get("/api/storefront/wishlist/", {"visitor_id": identity})
            self.assertEqual(response.status_code, 400, response.data)
            response = self.client.put("/api/storefront/wishlist/", {"visitor_id": identity, "product_ids": []}, format="json")
            self.assertEqual(response.status_code, 400, response.data)
            self.client.force_authenticate(self.customer_a)
            response = self.client.get("/api/storefront/wishlist/", {"visitor_id": "ignored-browser-id"})
            self.assertEqual(response.status_code, 200, response.data)
            self.assertEqual(response.data["productIds"], [self.product_a.pk])

    def test_own_tenant_customer_can_use_guest_wishlist_and_cart(self):
        with override_settings(STOREFRONT_ORGANIZATION_ID=self.a.pk):
            response = self.client.get("/api/storefront/wishlist/", {"visitor_id": "guest-test-123"})
            self.assertEqual(response.status_code, 200, response.data)
            self.client.force_authenticate(self.customer_a)
            response = self.client.get("/api/storefront/cart/", {"visitor_id": "test-cart"})
            self.assertEqual(response.status_code, 200, response.data)
