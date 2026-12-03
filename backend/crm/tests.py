from datetime import date, timedelta
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase
from accounts.views import issue_session_tokens

from accounts.models import User, Organization
from crm.models import (
    AuditLog,
    Category,
    Customer,
    Lead,
    Notification,
    Product,
    StockMovement,
    Order,
    ProductReview,
)


class AuditLogAPITests(APITestCase):
    def setUp(self):
        self.org_a = Organization.objects.create(
            name="Organization A"
        )
        self.org_b = Organization.objects.create(
            name="Organization B"
        )

        self.admin_a = User.objects.create_user(
            email="admin_a@test.com",
            password="Test@12345",
            role="ADMIN",
            organization=self.org_a,
        )
        self.superadmin = User.objects.create_superuser(
            email="superadmin@test.com",
            password="Test@12345",
        )
        self.admin_b = User.objects.create_user(
            email="admin_b@test.com",
            password="Test@12345",
            role="ADMIN",
            organization=self.org_b,
        )
        self.sales_a = User.objects.create_user(
            email="sales_a@test.com",
            password="Test@12345",
            role="SALES",
            organization=self.org_a,
        )

        self.customer = Customer.objects.create(
            organization=self.org_a,
            first_name="John",
            last_name="Doe",
            email="john@test.com",
            phone="9876543210",
            lifecycle_stage="LEAD",
        )

        self.log_a = AuditLog.objects.create(
            organization=self.org_a,
            user=self.admin_a,
            action="CREATE",
            entity_type="Customer",
            entity_id=str(self.customer.id),
            description="Created John Doe",
        )
        self.log_b = AuditLog.objects.create(
            organization=self.org_b,
            user=self.admin_b,
            action="CREATE",
            entity_type="Order",
            entity_id="999",
            description="Other organization's order",
        )

        self.audit_url = "/api/crm/audit-logs/"

    def authenticate(self, user):
        self.client.force_authenticate(user=user)

    def response_items(self, response):
        # Supports paginated and non-paginated list responses.
        if isinstance(response.data, dict):
            return response.data.get("results", [])
        return response.data

    def test_customer_creation_creates_audit_log(self):
        self.sales_a.crm_permissions = ["customers"]
        self.sales_a.save(update_fields=["crm_permissions"])
        self.authenticate(self.sales_a)

        response = self.client.post(
            "/api/crm/customers/",
            {
                "first_name": "Jane",
                "last_name": "Smith",
                "email": "jane@test.com",
                "phone": "9876543211",
                "lifecycle_stage": "LEAD",
                "is_active": True,
            },
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

        customer = Customer.objects.get(email="jane@test.com")
        self.assertTrue(
            AuditLog.objects.filter(
                organization=self.org_a,
                user=self.sales_a,
                action="CREATE",
                entity_type="Customer",
                entity_id=str(customer.id),
            ).exists()
        )

    def test_audit_endpoint_requires_authentication(self):
        response = self.client.get(self.audit_url)
        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_organization_admin_reads_only_own_tenant(self):
        self.authenticate(self.admin_a)
        for params in ({}, {"organization_id": self.org_b.pk}):
            response = self.client.get(self.audit_url, params)
            self.assertEqual(response.status_code, 200)
            self.assertEqual({row["organization_id"] for row in self.response_items(response)}, {self.org_a.pk})
        self.authenticate(self.admin_b)
        response = self.client.get(self.audit_url)
        self.assertEqual(response.status_code, 200)
        self.assertEqual({row["organization_id"] for row in self.response_items(response)}, {self.org_b.pk})

    def test_platform_superuser_cannot_use_tenant_audit_api(self):
        self.authenticate(self.superadmin)
        self.assertEqual(self.client.get(self.audit_url).status_code, 403)

    def test_locked_inactive_or_unassigned_admin_denied(self):
        for attr, value in (("is_active", False), ("security_locked_at", timezone.now()), ("organization_id", None)):
            old = getattr(self.admin_a, attr)
            setattr(self.admin_a, attr, value)
            self.authenticate(self.admin_a)
            self.assertEqual(self.client.get(self.audit_url).status_code, 403)
            setattr(self.admin_a, attr, old)

    def test_management_cannot_read_audit_logs(self):
        management = User.objects.create_user(
            email="manager@test.com",
            password="Test@12345",
            role="MANAGEMENT",
            organization=self.org_a,
        )
        self.authenticate(management)

        response = self.client.get(self.audit_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_sales_cannot_read_audit_logs(self):
        self.authenticate(self.sales_a)

        response = self.client.get(self.audit_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_audit_endpoint_is_read_only(self):
        self.client.force_authenticate(user=self.admin_a)

        payload = {
            "action": "CREATE",
            "entity_type": "Customer",
            "entity_id": "123",
            "description": "Attempted API log creation",
        }

        for method in ("post", "put", "patch", "delete"):
            with self.subTest(method=method):
                response = getattr(self.client, method)(
                    self.audit_url,
                    payload,
                    format="json",
                )
                self.assertIn(
                    response.status_code,
                    {
                        status.HTTP_405_METHOD_NOT_ALLOWED,
                        status.HTTP_404_NOT_FOUND,
                    },
                )

        self.assertFalse(
            AuditLog.objects.filter(
                entity_id="123",
                description="Attempted API log creation",
            ).exists()
        )

    def test_filter_by_action(self):
        self.authenticate(self.admin_a)

        response = self.client.get(
            self.audit_url,
            {"action": "CREATE"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            all(
                item["action"] == "CREATE"
                for item in self.response_items(response)
            )
        )

    def test_filter_by_entity_type(self):
        self.authenticate(self.admin_a)

        response = self.client.get(
            self.audit_url,
            {"entity_type": "Customer"},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertTrue(
            all(
                item["entity_type"].lower() == "customer"
                for item in self.response_items(response)
            )
        )

    def test_invalid_action_returns_400(self):
        self.authenticate(self.admin_a)

        response = self.client.get(
            self.audit_url,
            {"action": "INVALID"},
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_invalid_date_returns_400(self):
        self.authenticate(self.admin_a)

        response = self.client.get(
            self.audit_url,
            {"start_date": "not-a-date"},
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_start_date_after_end_date_returns_400(self):
        self.authenticate(self.admin_a)

        response = self.client.get(
            self.audit_url,
            {
                "start_date": "2026-10-11",
                "end_date": "2026-10-01",
            },
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

    def test_date_filter_returns_only_matching_logs(self):
        self.authenticate(self.admin_a)
        now = timezone.now()
        today = timezone.localdate(now).isoformat()
        old_log = AuditLog.objects.create(
            organization=self.org_a,
            user=self.admin_a,
            action="CREATE",
            entity_type="Customer",
            entity_id="old-date-record",
            description="Previous day audit event",
        )
        AuditLog.objects.filter(pk=old_log.pk).update(
            created_at=now - timedelta(days=1),
        )
        AuditLog.objects.filter(pk__in=[self.log_a.pk, self.log_b.pk]).update(
            created_at=now,
        )

        response = self.client.get(
            self.audit_url,
            {"start_date": today, "end_date": today},
        )

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            {str(item["entity_id"]) for item in self.response_items(response)},
            {str(self.customer.id)},
        )

    def test_legacy_audit_permission_does_not_grant_staff_access(self):
        for role in ("SALES", "SUPPORT", "MARKETING", "OPERATIONS", "MANAGEMENT", "ANALYST", "FINANCE", "CUSTOMER"):
            self.sales_a.role = role
            self.sales_a.crm_permissions = ["auditLogs"]
            self.authenticate(self.sales_a)
            self.assertEqual(self.client.get(self.audit_url).status_code, 403)

    def test_customer_overview_does_not_expose_staff_audit_records(self):
        self.sales_a.crm_permissions = ["customerDetails"]
        self.sales_a.save(update_fields=["crm_permissions"])
        self.authenticate(self.sales_a)
        account = User.objects.create_user(email=self.customer.email, role="CUSTOMER", organization=self.org_a)
        AuditLog.objects.create(organization=self.org_a, user=account, action="UPDATE", entity_type="User", entity_id=str(account.pk), description="Customer self-service event")
        response = self.client.get(f"/api/crm/customers/{self.customer.pk}/profile-overview/")
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn(self.log_a.description, str(response.data))
        self.assertIn("Customer self-service event", str(response.data))


class ProductAccessAPITests(APITestCase):
    """Product reads are public; catalogue writes are restricted to Management."""

    def setUp(self):
        self.organization = Organization.objects.create(name="Product organization")
        self.category = Category.objects.create(
            organization=self.organization,
            name="Accessories",
        )
        self.product = Product.objects.create(
            organization=self.organization,
            category=self.category,
            name="Public product",
            sku="PUBLIC-001",
            brand="Prochamps",
            price="99.00",
            stock=5,
            status=Product.ProductStatus.ACTIVE,
        )
        self.management = User.objects.create_user(
            email="manager-products@test.com",
            password="Test@12345",
            role="MANAGEMENT",
            organization=self.organization,
            crm_permissions=["products"],
        )
        self.sales = User.objects.create_user(
            email="sales-products@test.com",
            password="Test@12345",
            role="SALES",
            organization=self.organization,
        )

    def authenticate(self, user):
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {issue_session_tokens(user)[0]}"
        )

    def payload(self, sku="MANAGED-001"):
        return {
            "name": "Managed product",
            "sku": sku,
            "brand": "Prochamps",
            "category_name": self.category.name,
            "price": "149.00",
            "stock": 3,
            "status": "Draft",
        }

    def test_product_list_is_public(self):
        with override_settings(
            STOREFRONT_ORGANIZATION_ID=self.organization.pk,
        ):
            response = self.client.get("/api/crm/products/")

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )

        self.assertEqual(
            len(response.data),
            1,
            response.data,
        )

        self.assertEqual(
            response.data[0]["id"],
            self.product.id,
        )

    def test_non_management_user_cannot_create_product(self):
        self.authenticate(self.sales)

        response = self.client.post(
            "/api/crm/products/", self.payload(), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

    def test_management_user_can_create_product_in_own_organization(self):
        self.authenticate(self.management)

        response = self.client.post(
            "/api/crm/products/", self.payload(), format="json"
        )

        self.assertEqual(response.status_code, status.HTTP_201_CREATED)
        product = Product.objects.get(sku="MANAGED-001")
        self.assertEqual(product.organization, self.organization)
        self.assertTrue(
            StockMovement.objects.filter(
                product=product,
                movement_type=StockMovement.MovementType.RESTOCK,
                quantity_delta=3,
            ).exists()
        )
    def test_management_role_without_products_permission_cannot_create_product(self):
        manager = User.objects.create_user(
            email="manager-no-permission@test.com",
            password="Test@12345",
            role="MANAGEMENT",
            organization=self.organization,
            crm_permissions=[],
        )

        self.authenticate(manager)

        response = self.client.post(
            "/api/crm/products/",
            self.payload("DENIED-001"),
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

    def test_sales_user_with_products_permission_can_create_product(self):
        self.sales.crm_permissions = ["products"]
        self.sales.save(update_fields=["crm_permissions"])

        self.authenticate(self.sales)

        response = self.client.post(
            "/api/crm/products/",
            self.payload("SALES-001"),
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_201_CREATED,
            response.data,
        )

        product = Product.objects.get(sku="SALES-001")

        self.assertEqual(
            product.organization_id,
            self.organization.pk,
        )


class CRMIndividualPermissionAndNotificationTests(APITestCase):
    def setUp(self):
        self.org_a = Organization.objects.create(name="Permission Org A")
        self.org_b = Organization.objects.create(name="Permission Org B")
        self.sales_leads = self.make_employee(
            "sales-leads@test.com", "SALES", self.org_a, ["leads"]
        )
        self.sales_no_orders = self.make_employee(
            "sales-no-orders@test.com", "SALES", self.org_a, ["leads"]
        )
        self.sales_orders = self.make_employee(
            "sales-orders@test.com", "SALES", self.org_a, ["orders"]
        )
        self.sales_no_permissions = self.make_employee(
            "sales-none@test.com", "SALES", self.org_a, []
        )
        self.support_no_permissions = self.make_employee(
            "support-none@test.com", "SUPPORT", self.org_a, []
        )
        self.marketing_no_permissions = self.make_employee(
            "marketing-none@test.com", "MARKETING", self.org_a, []
        )

        Lead.objects.create(
            organization=self.org_a,
            name="Organization A lead",
            email="lead-a@test.com",
        )
        Lead.objects.create(
            organization=self.org_b,
            name="Organization B lead",
            email="lead-b@test.com",
        )

    def make_employee(self, email, role, organization, permissions):
        return User.objects.create_user(
            email=email,
            password="test-password-123",
            role=role,
            organization=organization,
            crm_permissions=permissions,
            is_active=True,
        )

    def authenticate(self, user):
        token = issue_session_tokens(user)[0]
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {token}")

    @staticmethod
    def response_items(response):
        if isinstance(response.data, dict):
            return response.data.get("results", [])
        return response.data

    def test_explicit_page_permissions_are_authoritative_for_same_role(self):
        self.authenticate(self.sales_leads)
        response = self.client.get("/api/crm/leads/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)
        self.assertEqual(
            [row["name"] for row in self.response_items(response)],
            ["Organization A lead"],
        )

        self.authenticate(self.sales_no_orders)
        response = self.client.get("/api/crm/orders/")
        self.assertEqual(response.status_code, status.HTTP_403_FORBIDDEN)

        self.authenticate(self.sales_orders)
        response = self.client.get("/api/crm/orders/")
        self.assertEqual(response.status_code, status.HTTP_200_OK, response.data)

    def test_notifications_are_available_without_page_permissions(self):
        for employee in (
            self.sales_no_permissions,
            self.support_no_permissions,
            self.marketing_no_permissions,
            self.make_employee(
                "future-role@test.com", "FUTURE_ROLE", self.org_a, []
            ),
        ):
            with self.subTest(role=employee.role):
                self.authenticate(employee)
                response = self.client.get("/api/crm/notifications/")
                self.assertEqual(
                    response.status_code,
                    status.HTTP_200_OK,
                    response.data,
                )

    def test_notification_visibility_read_state_and_tenant_isolation(self):
        shared = Notification.objects.create(
            organization=self.org_a,
            title="Staff update",
            message="A notification for every employee in this organization.",
            audience="crm",
        )
        private = Notification.objects.create(
            organization=self.org_a,
            title="Private update",
            message="Only the intended employee can see this.",
            audience="crm",
            recipient_email=self.sales_no_permissions.email,
        )
        customer_only = Notification.objects.create(
            organization=self.org_a,
            title="Customer update",
            message="This must stay in the customer notification center.",
            audience="customer",
            recipient_emails=[self.sales_no_permissions.email],
        )
        other_org = Notification.objects.create(
            organization=self.org_b,
            title="Other organization",
            message="This belongs to a different tenant.",
            audience="crm",
        )

        self.authenticate(self.sales_no_permissions)
        response = self.client.get("/api/crm/notifications/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        rows = self.response_items(response)
        self.assertEqual(
            {row["id"] for row in rows},
            {shared.pk, private.pk},
        )
        self.assertTrue(all(row["read"] is False for row in rows))

        read_response = self.client.post(
            f"/api/crm/notifications/{shared.pk}/read/", {}, format="json"
        )
        self.assertEqual(read_response.status_code, status.HTTP_200_OK)
        self.assertTrue(read_response.data["read"])

        self.authenticate(self.support_no_permissions)
        response = self.client.get("/api/crm/notifications/")
        shared_row = next(row for row in self.response_items(response) if row["id"] == shared.pk)
        self.assertFalse(shared_row["read"])

        private_read_response = self.client.post(
            f"/api/crm/notifications/{private.pk}/read/", {}, format="json"
        )
        self.assertEqual(
            private_read_response.status_code,
            status.HTTP_403_FORBIDDEN,
        )
        other_org_read_response = self.client.post(
            f"/api/crm/notifications/{other_org.pk}/read/", {}, format="json"
        )
        self.assertEqual(
            other_org_read_response.status_code,
            status.HTTP_404_NOT_FOUND,
        )

    def test_employee_cannot_access_another_organizations_crm_records(self):
        self.authenticate(self.sales_leads)
        response = self.client.get("/api/crm/leads/")
        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [row["name"] for row in self.response_items(response)],
            ["Organization A lead"],
        )

    def test_customer_and_unassigned_account_cannot_use_staff_notifications(self):
        customer = User.objects.create_user(
            email="customer-notifications@test.com",
            password="test-password-123",
            role="CUSTOMER",
            organization=self.org_a,
            crm_permissions=["communications"],
        )
        unassigned = self.make_employee(
            "unassigned@test.com", "SALES", None, []
        )
        for user in (customer, unassigned):
            with self.subTest(user=user.email):
                self.authenticate(user)
                response = self.client.get("/api/crm/notifications/")
                self.assertEqual(
                    response.status_code,
                    status.HTTP_403_FORBIDDEN,
                )


class ProductReviewAPITests(APITestCase):
    """Order-linked product reviews and customer review history."""

    def setUp(self):
        self.organization = Organization.objects.create(
            name="Review Test Organization"
        )

        # The public storefront review API uses this configured organization.
        self.settings_override = override_settings(
            STOREFRONT_ORGANIZATION_ID=self.organization.pk
        )
        self.settings_override.enable()

        self.category = Category.objects.create(
            organization=self.organization,
            name="Review Test Accessories",
        )

        self.product = Product.objects.create(
            organization=self.organization,
            category=self.category,
            name="Review Test Product",
            sku="REVIEW-TEST-001",
            brand="TechGear",
            price="1000.00",
            stock=10,
            status=Product.ProductStatus.ACTIVE,
        )

        self.customer_user = User.objects.create_user(
            email="review-customer@test.com",
            password="Test@12345",
            role="CUSTOMER",
            organization=self.organization,
            is_active=True,
        )

        self.other_customer_user = User.objects.create_user(
            email="other-review-customer@test.com",
            password="Test@12345",
            role="CUSTOMER",
            organization=self.organization,
            is_active=True,
        )

        self.customer = Customer.objects.create(
            organization=self.organization,
            first_name="Review",
            last_name="Customer",
            email=self.customer_user.email,
            phone="9876543210",
            lifecycle_stage="LEAD",
        )

        self.other_customer = Customer.objects.create(
            organization=self.organization,
            first_name="Other",
            last_name="Customer",
            email=self.other_customer_user.email,
            phone="9876543211",
            lifecycle_stage="LEAD",
        )

        self.first_order = self.make_order(
            self.customer_user,
            self.customer,
            "TG-REVIEW-001",
            Order.OrderStatus.DELIVERED,
        )

        self.second_order = self.make_order(
            self.customer_user,
            self.customer,
            "TG-REVIEW-002",
            Order.OrderStatus.SHIPPED,
        )

        self.other_order = self.make_order(
            self.other_customer_user,
            self.other_customer,
            "TG-REVIEW-003",
            Order.OrderStatus.DELIVERED,
        )

        self.pending_order = self.make_order(
            self.customer_user,
            self.customer,
            "TG-REVIEW-004",
            Order.OrderStatus.PENDING,
        )

        self.review_url = (
            f"/api/storefront/products/{self.product.pk}/reviews/"
        )

        self.my_reviews_url = "/api/storefront/account/reviews/"

    def tearDown(self):
        self.settings_override.disable()
        super().tearDown()

    def make_order(self, user, customer, order_number, order_status):
        return Order.objects.create(
            organization=self.organization,
            customer=customer,
            source_user=user,
            order_number=order_number,
            amount="1000.00",
            status=order_status,
            order_date=timezone.now(),
            crm_data={
                "items": [
                    {
                        "id": self.product.pk,
                        "name": self.product.name,
                        "price": 1000,
                        "quantity": 1,
                    }
                ]
            },
        )

    def authenticate(self, user):
        token = issue_session_tokens(user)[0]
        self.client.credentials(
            HTTP_AUTHORIZATION=f"Bearer {token}"
        )

    def review_payload(self, order_number):
        return {
            "order_number": order_number,
            "reviewer_name": "Test Customer",
            "rating": 5,
            "title": "Excellent product",
            "comment": (
                "The product works very well and "
                "the overall quality is excellent."
            ),
        }

    @staticmethod
    def response_items(response):
        if isinstance(response.data, dict):
            return response.data.get("results", [])
        return response.data

    def test_same_product_can_be_reviewed_for_two_different_orders(self):
        self.authenticate(self.customer_user)

        first_response = self.client.post(
            self.review_url,
            self.review_payload(self.first_order.order_number),
            format="json",
        )

        self.assertEqual(
            first_response.status_code,
            status.HTTP_201_CREATED,
            first_response.data,
        )

        second_response = self.client.post(
            self.review_url,
            self.review_payload(self.second_order.order_number),
            format="json",
        )

        self.assertEqual(
            second_response.status_code,
            status.HTTP_201_CREATED,
            second_response.data,
        )

        reviews = ProductReview.objects.filter(
            customer_user=self.customer_user,
            product=self.product,
        )

        self.assertEqual(reviews.count(), 2)

        self.assertSetEqual(
            set(reviews.values_list("order_id", flat=True)),
            {self.first_order.pk, self.second_order.pk},
        )

        self.assertTrue(
            all(review.verified_purchase for review in reviews)
        )

    def test_duplicate_review_for_same_order_is_rejected(self):
        self.authenticate(self.customer_user)

        first_response = self.client.post(
            self.review_url,
            self.review_payload(self.first_order.order_number),
            format="json",
        )

        self.assertEqual(
            first_response.status_code,
            status.HTTP_201_CREATED,
            first_response.data,
        )

        duplicate_response = self.client.post(
            self.review_url,
            self.review_payload(self.first_order.order_number),
            format="json",
        )

        self.assertEqual(
            duplicate_response.status_code,
            status.HTTP_409_CONFLICT,
        )

        self.assertEqual(
            ProductReview.objects.filter(
                order=self.first_order,
                product=self.product,
            ).count(),
            1,
        )

    def test_customer_cannot_review_another_customers_order(self):
        self.authenticate(self.customer_user)

        response = self.client.post(
            self.review_url,
            self.review_payload(self.other_order.order_number),
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_403_FORBIDDEN,
        )

        self.assertFalse(
            ProductReview.objects.filter(
                order=self.other_order,
                product=self.product,
            ).exists()
        )

    def test_review_is_rejected_before_order_shipment(self):
        self.authenticate(self.customer_user)

        response = self.client.post(
            self.review_url,
            self.review_payload(self.pending_order.order_number),
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_400_BAD_REQUEST,
        )

        self.assertFalse(
            ProductReview.objects.filter(
                order=self.pending_order,
                product=self.product,
            ).exists()
        )

    def test_my_reviews_returns_only_logged_in_customers_reviews(self):
        own_review = ProductReview.objects.create(
            organization=self.organization,
            product=self.product,
            customer_user=self.customer_user,
            order=self.first_order,
            visitor_id=f"customer-{self.customer_user.pk}",
            reviewer_name="Review Customer",
            rating=5,
            title="My own review",
            comment="This product works exactly as expected.",
            status=ProductReview.ReviewStatus.PENDING,
            verified_purchase=True,
        )

        ProductReview.objects.create(
            organization=self.organization,
            product=self.product,
            customer_user=self.other_customer_user,
            order=self.other_order,
            visitor_id=f"customer-{self.other_customer_user.pk}",
            reviewer_name="Other Customer",
            rating=4,
            title="Another customer review",
            comment="This product has good overall quality.",
            status=ProductReview.ReviewStatus.APPROVED,
            verified_purchase=True,
        )

        self.authenticate(self.customer_user)

        response = self.client.get(self.my_reviews_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_200_OK,
            response.data,
        )

        rows = self.response_items(response)

        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["id"], own_review.pk)
        self.assertEqual(
            rows[0]["order_number"],
            self.first_order.order_number,
        )

    def test_review_submission_requires_customer_authentication(self):
        response = self.client.post(
            self.review_url,
            self.review_payload(self.first_order.order_number),
            format="json",
        )

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )

    def test_my_reviews_requires_customer_authentication(self):
        response = self.client.get(self.my_reviews_url)

        self.assertEqual(
            response.status_code,
            status.HTTP_401_UNAUTHORIZED,
        )
