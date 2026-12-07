from types import SimpleNamespace
from unittest import skipUnless
from django.db import connection
from django.test import SimpleTestCase, override_settings
from rest_framework.test import APITestCase, APIClient
from accounts.models import Organization
from . import razorpay_demo_scope as demo
from .checkout_service import CheckoutConflict
from .models import Order, CheckoutAllocation
from .razorpay_service import enabled
from .test_checkout_allocation import CheckoutFixtures


@override_settings(RAZORPAY_DEMO_ENABLED=True, RAZORPAY_DEMO_ORGANIZATION_ID=2,
                   RAZORPAY_DEMO_CUSTOMER_IDS={12}, RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=True)
class ScopeTests(SimpleTestCase):
    def buyer(self, pk=12, organization_id=2, **changes):
        return SimpleNamespace(**{**dict(pk=pk, organization_id=organization_id, is_authenticated=True,
            is_active=True, role='CUSTOMER', is_staff=False, is_superuser=False, security_locked_at=None), **changes})

    def test_only_selected_tenant_and_buyer(self):
        self.assertTrue(demo.customer_allowed(self.buyer()))
        self.assertFalse(demo.customer_allowed(self.buyer(organization_id=1)))
        self.assertFalse(demo.customer_allowed(self.buyer(pk=13)))
        with self.settings(RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=False):
            self.assertFalse(demo.checkout_allowed(self.buyer()))

    @override_settings(RAZORPAY_DEMO_ALL_CUSTOMERS=True, RAZORPAY_DEMO_SHARED_ORGANIZATION=True,
                       RAZORPAY_PRIMARY_ORGANIZATION_ID=2, RAZORPAY_DEMO_CUSTOMER_IDS=frozenset())
    def test_all_customer_mode_checks_eligibility_and_freeze(self):
        self.assertTrue(demo.checkout_allowed(self.buyer(pk=100)))
        self.assertTrue(demo.checkout_allowed(self.buyer(pk=101)))
        for changes in (dict(organization_id=1), dict(is_authenticated=False), dict(is_active=False),
                        dict(role='MANAGEMENT'), dict(is_staff=True), dict(is_superuser=True), dict(security_locked_at='locked')):
            with self.subTest(changes=changes):
                self.assertFalse(demo.checkout_allowed(self.buyer(**changes)))
        with self.settings(RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=False):
            self.assertFalse(demo.checkout_allowed(self.buyer(pk=100)))
            self.assertTrue(demo.customer_allowed(self.buyer(pk=100)))

    def test_allocation_requires_both_tenant_and_server_marker(self):
        for tenant, marker, allowed in ((2,2,True),(1,2,False),(2,1,False),(2,None,False)):
            record = SimpleNamespace(organization_id=tenant,order=SimpleNamespace(organization_id=tenant,crm_data={'paymentDemoScope':marker}))
            if allowed:
                demo.require_allocation(record)
            else:
                with self.assertRaises(CheckoutConflict):
                    demo.require_allocation(record)


@skipUnless(connection.vendor == 'postgresql', 'Requires isolated PostgreSQL checkout locks')
@override_settings(DEBUG=False, SETTINGS_MODULE='config.settings', RAZORPAY_DEMO_ENABLED=True,
    RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=True, RAZORPAY_TEST_ENABLED=True, RAZORPAY_KEY_ID='rzp_test_fixture',
    RAZORPAY_KEY_SECRET='fixture-only', SESSION_COOKIE_SECURE=True, CSRF_COOKIE_SECURE=True, SECURE_SSL_REDIRECT=True,
    STAFF_TOTP_REQUIRED=True, ACTION_STEP_UP_REQUIRED=True, ACTION_QUOTA_ENABLED=True,
    SECURE_CHECKOUT_ENABLED=True, PRODUCT_CREATE_APPROVAL_REQUIRED=True, COUPON_APPROVAL_REQUIRED=True,
    ORDER_FULFILLMENT_APPROVAL_REQUIRED=True, SHIPMENT_APPROVAL_REQUIRED=True, DELIVERY_APPROVAL_REQUIRED=True,
    RETURN_APPROVAL_REQUIRED=True)
class DemoCheckoutTests(CheckoutFixtures, APITestCase):
    def setUp(self):
        super().setUp()
        self.primary = Organization.objects.create(name='Primary test tenant')
        # Nested Django settings holders reset SETTINGS_MODULE to None. Keep the
        # simulated Render module explicit in the innermost test configuration.
        config = override_settings(SETTINGS_MODULE='config.settings',
            RAZORPAY_DEMO_ORGANIZATION_ID=self.org.pk,
            RAZORPAY_PRIMARY_ORGANIZATION_ID=self.primary.pk, RAZORPAY_DEMO_CUSTOMER_IDS={self.customer.pk},
            SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO','https'))
        config.enable()
        self.addCleanup(config.disable)
        self.client.defaults['HTTP_X_FORWARDED_PROTO'] = 'https'
        self.assertTrue(enabled(), 'Demo test fixture must enable the gateway policy.')

    def test_unlisted_buyer_cannot_allocate_stock(self):
        other = self.make_customer('not-authorized')
        self.client.force_authenticate(other)
        for method in ('Cash on Delivery','UPI'):
            self.assertEqual(self.send(self.body(payment_method=method)).status_code,503)
        self.product.refresh_from_db()
        self.assertEqual(self.product.stock,5)
        self.assertFalse(Order.objects.exists())

    def test_allowed_checkout_is_marked_and_query_scoped(self):
        response = self.send(self.body(payment_method='UPI'))
        self.assertEqual(response.status_code,201,response.data)
        record = CheckoutAllocation.objects.get()
        self.assertEqual(record.order.crm_data['paymentDemoScope'],self.org.pk)
        self.assertEqual(demo.allocations(CheckoutAllocation.objects.all()).count(),1)
        with self.settings(RAZORPAY_DEMO_ORGANIZATION_ID=self.primary.pk):
            self.assertEqual(demo.allocations(CheckoutAllocation.objects.all()).count(),0)

    def test_freeze_blocks_new_orders(self):
        with self.settings(SETTINGS_MODULE='config.settings', RAZORPAY_DEMO_ACCEPT_NEW_ORDERS=False):
            self.assertTrue(enabled(), 'Freeze must not disable gateway reconciliation.')
            response = self.send(self.body(payment_method='UPI'))
            self.assertEqual(response.status_code,503)
            self.assertIn('authorized test customers', str(response.data))
        self.assertFalse(Order.objects.exists())

    def test_existing_organization_demo_marks_new_orders_and_excludes_unmarked(self):
        with self.settings(SETTINGS_MODULE='config.settings', RAZORPAY_DEMO_SHARED_ORGANIZATION=True,
                           RAZORPAY_PRIMARY_ORGANIZATION_ID=self.org.pk):
            self.assertTrue(enabled())
            response = self.send(self.body(payment_method='UPI'))
            self.assertEqual(response.status_code,201,response.data)
            record = CheckoutAllocation.objects.get()
            self.assertEqual(record.order.crm_data['paymentDemoScope'],self.org.pk)
            self.assertTrue(demo.order_allowed(record.order))
            self.assertEqual(demo.allocations(CheckoutAllocation.objects.all()).count(),1)
            # A historical, unmarked order in the same tenant is not eligible.
            record.order.crm_data.pop('paymentDemoScope')
            record.order.save(update_fields=['crm_data'])
            self.assertFalse(demo.order_allowed(record.order))
            self.assertEqual(demo.allocations(CheckoutAllocation.objects.all()).count(),0)
            with self.assertRaises(CheckoutConflict):
                demo.require_allocation(record)

    def test_all_customer_mode_new_accounts_can_create_cod_and_online_orders(self):
        with self.settings(SETTINGS_MODULE='config.settings', RAZORPAY_DEMO_SHARED_ORGANIZATION=True,
                           RAZORPAY_PRIMARY_ORGANIZATION_ID=self.org.pk, RAZORPAY_DEMO_ALL_CUSTOMERS=True,
                           RAZORPAY_DEMO_CUSTOMER_IDS=frozenset()):
            self.assertTrue(enabled())
            for method, name in (('Cash on Delivery', 'new-cod'), ('UPI', 'new-online')):
                other = self.make_customer(name)
                self.client.force_authenticate(other)
                response = self.send(self.body(payment_method=method))
                self.assertEqual(response.status_code,201,response.data)
                record = CheckoutAllocation.objects.get(actor=other)
                self.assertEqual(record.order.crm_data['paymentDemoScope'],self.org.pk)
            self.product.refresh_from_db()
            self.assertEqual(self.product.stock,1)
