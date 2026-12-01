"""Run on the isolated local PostgreSQL database (not SQLite, not production)."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
import uuid

from django.core.cache import cache
from django.db import connection, close_old_connections, connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase, APIClient

from accounts.models import Organization, User
from .checkout_service import release_expired_reservation
from .models import Category, CheckoutAllocation as Allocation, CheckoutAllocationLine, DiscountCoupon, Order, Product, StockMovement, AuditLog

URL = '/api/storefront/account/orders/'


class CheckoutFixtures:
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Checkout test tenant')
        settings_scope = override_settings(STOREFRONT_ORGANIZATION_ID=self.org.pk)
        settings_scope.enable()
        self.addCleanup(settings_scope.disable)
        self.category = Category.objects.create(organization=self.org, name='CPU')
        self.product = Product.objects.create(organization=self.org, category=self.category, name='CPU', sku='CHECKOUT-1', brand='Demo', price='1000.00', mrp='1200.00', stock=5, status=Product.ProductStatus.ACTIVE)
        self.customer = self.make_customer('checkout-a')
        self.client.force_authenticate(self.customer)

    def make_customer(self, name, org=None):
        return User.objects.create_user(email=f'{name}@example.com', role='CUSTOMER', organization=org or self.org, is_active=True)

    def body(self, **changes):
        return {**{'items': [{'id': self.product.pk, 'quantity': 2}], 'address': {'name': 'Test Customer', 'phone': '9999999999', 'line': 'Test address', 'city': 'Pune'}, 'payment_method': 'Cash on Delivery', 'expected_total': '2000.00'}, **changes}

    def send(self, body=None, key=None, client=None):
        return (client or self.client).post(URL, self.body() if body is None else body, format='json', HTTP_IDEMPOTENCY_KEY=str(key or uuid.uuid4()))

    def coupon(self):
        return DiscountCoupon.objects.create(organization=self.org, code='SAVE', name='Save', discount_type='PERCENT', value='10.00', max_discount='100.00', usage_limit=1, is_active=True)


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL checkout row locks')
@override_settings(SECURE_CHECKOUT_ENABLED=True, CHECKOUT_RESERVATION_TEST_MODE=False, PRODUCT_CREATE_APPROVAL_REQUIRED=True, COUPON_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False, RAZORPAY_TEST_ENABLED=False, RAZORPAY_WEBHOOK_ENABLED=False)
class CheckoutAllocationTests(CheckoutFixtures, APITestCase):
    def test_cod_allocates_stock_and_coupon_once_with_retry(self):
        coupon = self.coupon(); key = uuid.uuid4()
        body = self.body(coupon_code='SAVE', expected_total='1900.00')
        first = self.send(body, key); self.assertEqual(first.status_code, 201, first.data)
        replay = self.send(body, key); self.assertEqual(replay.status_code, 200, replay.data)
        self.assertEqual(replay['Idempotency-Replayed'], 'true')
        self.assertEqual(first.data['id'], replay.data['id'])
        self.product.refresh_from_db(); coupon.refresh_from_db()
        self.assertEqual((self.product.stock, coupon.used_count), (3, 1))
        self.assertEqual(Order.objects.get().status, 'CONFIRMED')
        self.assertEqual(Order.objects.get().crm_data['paymentStatus'], 'Pay on delivery')
        self.assertEqual(Allocation.objects.get().state, 'COMMITTED')
        self.assertEqual(CheckoutAllocationLine.objects.get().quantity, 2)
        self.assertEqual(StockMovement.objects.get().quantity_delta, -2)
        self.assertEqual(AuditLog.objects.filter(entity_type='Order').count(), 1)

    def test_same_key_changed_payload_conflicts(self):
        key = uuid.uuid4(); self.assertEqual(self.send(key=key).status_code, 201)
        self.assertEqual(self.send(self.body(expected_total='2000.01'), key).status_code, 409)
        self.assertEqual(Order.objects.count(), 1)

    def test_client_cannot_inject_prices_payment_status_or_totals(self):
        for body in [self.body(payment_status='Paid'), self.body(items=[{'id': self.product.pk, 'quantity': 2, 'price': 1}]), self.body(expected_total='1.00')]:
            self.assertIn(self.send(body).status_code, (400, 409))
        self.assertFalse(Order.objects.exists())

    def test_invalid_duplicate_and_fractional_lines(self):
        for lines in [[{'id':self.product.pk,'quantity':True}], [{'id':self.product.pk,'quantity':1.5}], [{'id':self.product.pk,'quantity':1}]*2]:
            self.assertEqual(self.send(self.body(items=lines)).status_code, 400)
        self.assertFalse(Allocation.objects.exists())

    def test_insufficient_stock_leaves_no_order(self):
        self.assertEqual(self.send(self.body(items=[{'id':self.product.pk,'quantity':6}],expected_total='6000.00')).status_code, 400)
        self.product.refresh_from_db(); self.assertEqual(self.product.stock, 5)
        self.assertFalse(Order.objects.exists())

    def test_foreign_product_unavailable(self):
        org = Organization.objects.create(name='Other tenant'); cat = Category.objects.create(organization=org,name='Other')
        product = Product.objects.create(organization=org,category=cat,name='Other CPU',sku='OTHER',brand='Demo',price='1000.00',stock=5,status='Active')
        self.assertEqual(self.send(self.body(items=[{'id':product.pk,'quantity':2}])).status_code, 400)
        self.assertFalse(Order.objects.exists())

    def test_online_disabled_without_test_flag(self):
        for method in ('UPI','Credit / Debit Card'):
            self.assertEqual(self.send(self.body(payment_method=method)).status_code, 503)
        self.assertFalse(Order.objects.exists())
        self.assertFalse(StockMovement.objects.exists())

    @override_settings(SECURE_CHECKOUT_ENABLED=False)
    def test_checkout_disabled_does_not_fall_back(self):
        self.assertEqual(self.send().status_code, 503)
        self.assertFalse(Order.objects.exists())

    @override_settings(CHECKOUT_RESERVATION_TEST_MODE=True, DEBUG=True)
    def test_unpaid_hold_expiry_releases_coupon_and_stock_exactly_once(self):
        coupon = self.coupon(); key = uuid.uuid4(); body = self.body(payment_method='UPI',coupon_code='SAVE',expected_total='1900.00')
        response = self.send(body,key); self.assertEqual(response.status_code,201,response.data)
        record = Allocation.objects.get(); self.assertEqual(record.state,'HELD'); self.assertEqual(record.order.status,'PENDING')
        self.assertEqual(record.order.crm_data['paymentStatus'], 'Unpaid — local reservation test')
        self.assertIsNotNone(record.expires_at)
        self.assertFalse(hasattr(record, 'razorpay_attempt'))
        self.assertEqual(self.send(body).status_code,409)
        self.product.refresh_from_db(); coupon.refresh_from_db(); self.assertEqual((self.product.stock,coupon.used_count),(3,1))
        self.assertFalse(release_expired_reservation(self.org.pk,record.pk))
        Allocation.objects.filter(pk=record.pk).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertTrue(release_expired_reservation(self.org.pk,record.pk)); self.assertFalse(release_expired_reservation(self.org.pk,record.pk))
        self.product.refresh_from_db(); coupon.refresh_from_db(); record.refresh_from_db()
        self.assertEqual((self.product.stock,coupon.used_count,record.state,record.order.status),(5,0,'RELEASED','CANCELLED'))
        self.assertEqual(StockMovement.objects.count(),2)
        replay=self.send(body,key); self.assertEqual(replay.status_code,200); self.assertEqual(replay.data['status'],'CANCELLED')

    @override_settings(CHECKOUT_RESERVATION_TEST_MODE=True, DEBUG=False)
    def test_test_reservation_not_available_without_debug(self):
        self.assertEqual(self.send(self.body(payment_method='UPI')).status_code,503)

    def test_audit_failure_rolls_back_everything(self):
        coupon=self.coupon()
        with patch('crm.storefront_account_views._audit_storefront_action',side_effect=RuntimeError('test audit failure')):
            with self.assertRaises(RuntimeError): self.send(self.body(coupon_code='SAVE',expected_total='1900.00'))
        self.product.refresh_from_db();coupon.refresh_from_db()
        self.assertEqual((self.product.stock,coupon.used_count),(5,0));self.assertFalse(Order.objects.exists());self.assertFalse(StockMovement.objects.exists());self.assertFalse(Allocation.objects.exists())

    def test_direct_staff_status_and_shipment_blocked(self):
        response=self.send(); self.assertEqual(response.status_code,201,response.data)
        order=Order.objects.get(); staff=User.objects.create_user(email='staff-checkout@example.com',organization=self.org,role='OPERATIONS',crm_permissions=['orders','shipments'])
        client=APIClient();client.force_authenticate(staff)
        self.assertEqual(client.patch(f'/api/crm/orders/{order.order_number}/',{'status':'SHIPPED'},format='json').status_code,409)
        result=client.post('/api/crm/shipments/',{'order':order.pk,'carrier':'Test','tracking_number':'TEST-123'},format='json')
        self.assertEqual(result.status_code,409,result.data)
        order.refresh_from_db();self.assertEqual(order.status,'CONFIRMED')

    @override_settings(CUSTOMER_EMAIL_OTP_REQUIRED=True)
    def test_real_customer_jwt_session_required(self):
        from accounts.views import issue_session_tokens
        client = APIClient()
        self.assertEqual(self.send(client=client).status_code, 401)
        unverified, _ = issue_session_tokens(self.customer)
        client.credentials(HTTP_AUTHORIZATION='Bearer '+unverified)
        self.assertEqual(self.send(client=client).status_code, 401)
        verified, _ = issue_session_tokens(self.customer, customer_email_verified=True)
        client.credentials(HTTP_AUTHORIZATION='Bearer '+verified)
        self.assertEqual(self.send(client=client).status_code, 201)

    @override_settings(CHECKOUT_RESERVATION_TEST_MODE=True, DEBUG=True)
    def test_manual_stock_correction_blocked_during_hold(self):
        from .inventory_approvals import _snapshot, ApprovalConflict
        self.assertEqual(self.send(self.body(payment_method='UPI')).status_code,201)
        self.product.refresh_from_db()
        with self.assertRaises(ApprovalConflict):
            _snapshot({'product_id':self.product.pk,'expected_updated_at':self.product.updated_at.isoformat(),
                       'expected_stock':self.product.stock,'direction':'SET','quantity':5,'movement_type':'COUNT_CORRECTION'}, self.org.pk)

    def test_missing_identity_and_legacy_import_rejected(self):
        self.assertEqual(self.client.post(URL,self.body(),format='json').status_code,400)
        self.assertEqual(self.client.post(URL+'import-legacy/',{'orders':[]},format='json').status_code,409)
        self.assertFalse(Order.objects.exists())

    def test_other_customer_cannot_read_order(self):
        self.assertEqual(self.send().status_code,201)
        order=Order.objects.get();client=APIClient();client.force_authenticate(self.make_customer('checkout-b'))
        self.assertEqual(client.get(URL+order.order_number+'/').status_code,404)


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL checkout row locks')
@override_settings(SECURE_CHECKOUT_ENABLED=True, PRODUCT_CREATE_APPROVAL_REQUIRED=True, COUPON_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False, CHECKOUT_RESERVATION_TEST_MODE=False, RAZORPAY_TEST_ENABLED=False, RAZORPAY_WEBHOOK_ENABLED=False)
class CheckoutConcurrencyTests(CheckoutFixtures, TransactionTestCase):
    client_class = APIClient

    def race(self, users, keys, body):
        barrier=Barrier(2,timeout=15)
        def worker(user,key):
            close_old_connections()
            try:
                client=APIClient();client.force_authenticate(user);barrier.wait()
                return self.send(body,key,client).status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures=[pool.submit(worker,user,key) for user,key in zip(users,keys)]
            return sorted(f.result(timeout=30) for f in futures)

    def test_two_customers_cannot_oversell(self):
        other=self.make_customer('checkout-race-b')
        body=self.body(items=[{'id':self.product.pk,'quantity':3}],expected_total='3000.00')
        self.assertEqual(self.race([self.customer,other],[uuid.uuid4(),uuid.uuid4()],body),[201,400])
        self.product.refresh_from_db();self.assertEqual(self.product.stock,2);self.assertEqual(Order.objects.count(),1)

    def test_concurrent_same_key_only_allocates_once(self):
        key=uuid.uuid4()
        self.assertEqual(self.race([self.customer,self.customer],[key,key],self.body()),[200,201])
        self.product.refresh_from_db();self.assertEqual(self.product.stock,3);self.assertEqual(StockMovement.objects.count(),1)

    def test_coupon_last_use_is_not_double_consumed(self):
        coupon=self.coupon(); other=self.make_customer('checkout-coupon-race')
        body=self.body(coupon_code='SAVE',expected_total='1900.00')
        self.assertEqual(self.race([self.customer,other],[uuid.uuid4(),uuid.uuid4()],body),[201,400])
        coupon.refresh_from_db();self.product.refresh_from_db()
        self.assertEqual((coupon.used_count,self.product.stock),(1,3))
        self.assertEqual(Order.objects.count(),1)
