"""Mocked provider tests; use isolated PostgreSQL. Never sends a real payment."""
import hashlib
import hmac
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection, close_old_connections, connections
from django.test import override_settings, TransactionTestCase
from rest_framework.test import APITestCase, APIClient

from .checkout_service import CheckoutUnavailable, release_expired_reservation
from .models import AuditLog, CheckoutAllocation as Allocation, Order, RazorpayAttempt, StockMovement
from .test_checkout_allocation import CheckoutFixtures, URL


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL checkout locks')
@override_settings(DEBUG=True, SECURE_CHECKOUT_ENABLED=True, CHECKOUT_RESERVATION_TEST_MODE=False,
    PRODUCT_CREATE_APPROVAL_REQUIRED=True, COUPON_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False,
    RAZORPAY_TEST_ENABLED=True, RAZORPAY_KEY_ID='rzp_test_fixture', RAZORPAY_KEY_SECRET='fixture-only')
class RazorpayCheckoutTests(CheckoutFixtures, APITestCase):
    def reserve(self):
        result = self.send(self.body(payment_method='UPI'))
        self.assertEqual(result.status_code, 201, result.data)
        order = Order.objects.get()
        self.assertEqual(order.status, 'PENDING')
        self.assertEqual(order.crm_data['paymentStatus'], 'Unpaid — Razorpay test reservation')
        self.assertIsNone(Allocation.objects.get().expires_at)
        return order

    def endpoint(self, order, suffix):
        return URL + order.order_number + '/payment/' + suffix + '/'

    def create_reply(self, order):
        return {'id':'order_fixture', 'amount':200000, 'currency':'INR', 'receipt':order.order_number, 'status':'created'}

    def start(self, order):
        with patch('crm.razorpay_service.gateway', return_value=self.create_reply(order)) as gateway:
            response = self.client.post(self.endpoint(order,'start'), {}, format='json')
            self.assertEqual(response.status_code, 200, response.data)
            gateway.assert_called_once_with('POST', 'orders', {'amount':200000,'currency':'INR','receipt':order.order_number,'partial_payment':False})
        return response

    def callback(self, **changes):
        signature = hmac.new(b'fixture-only',b'order_fixture|pay_fixture',hashlib.sha256).hexdigest()
        return {**{'razorpay_order_id':'order_fixture','razorpay_payment_id':'pay_fixture','razorpay_signature':signature},**changes}

    def captured(self, **changes):
        return {**{'id':'pay_fixture','order_id':'order_fixture','amount':200000,'currency':'INR','status':'captured','captured':True,'amount_refunded':0}, **changes}

    def test_create_is_server_priced_and_idempotent(self):
        order = self.reserve(); result = self.start(order)
        self.assertEqual(result.data['checkout']['amount'],200000)
        self.assertNotIn('secret',str(result.data).lower())
        with patch('crm.razorpay_service.gateway') as gateway:
            replay = self.client.post(self.endpoint(order,'start'),{},format='json')
            self.assertEqual(replay.data,result.data); gateway.assert_not_called()
        self.product.refresh_from_db(); self.assertEqual(self.product.stock,3)
        self.assertEqual(RazorpayAttempt.objects.count(),1)

    def test_capture_commits_exactly_once(self):
        order = self.reserve(); self.start(order)
        with patch('crm.razorpay_service.gateway',return_value=self.captured()) as gateway:
            for _ in range(2):
                reply = self.client.post(self.endpoint(order,'verify'),self.callback(),format='json')
                self.assertEqual(reply.status_code,200,reply.data)
                self.assertEqual(reply.data['status'],'CONFIRMED')
            gateway.assert_called_once_with('GET','payments/pay_fixture')
        order.refresh_from_db(); self.product.refresh_from_db()
        self.assertEqual(order.crm_data['paymentStatus'],'Paid — Razorpay Test Mode')
        self.assertEqual(Allocation.objects.get().state,'COMMITTED')
        self.assertEqual(self.product.stock,3)
        self.assertEqual(StockMovement.objects.count(),1)
        self.assertEqual(AuditLog.objects.filter(entity_type='Order',action='UPDATE').count(),1)

    def test_invalid_signature_and_client_amount_are_rejected(self):
        order=self.reserve(); self.start(order)
        with patch('crm.razorpay_service.gateway') as gateway:
            for body in (self.callback(razorpay_signature='0'*64), self.callback(razorpay_order_id='order_foreign'), self.callback(amount=1)):
                reply=self.client.post(self.endpoint(order,'verify'),body,format='json')
                self.assertEqual(reply.status_code,400,reply.data)
            gateway.assert_not_called()
        self.assertEqual(Allocation.objects.get().state,'HELD')

    def test_wrong_amount_currency_order_or_unsettled_capture_rejected(self):
        order=self.reserve(); self.start(order)
        for changes in ({'amount':1},{'currency':'USD'},{'order_id':'order_foreign'},{'status':'authorized','captured':False},{'amount_refunded':1}):
            with patch('crm.razorpay_service.gateway',return_value=self.captured(**changes)):
                reply=self.client.post(self.endpoint(order,'verify'),self.callback(),format='json')
                self.assertEqual(reply.status_code,409,reply.data)
        self.assertEqual(Allocation.objects.get().state,'HELD')

    def test_creation_timeout_retains_claim_and_prevents_second_create(self):
        order=self.reserve()
        with patch('crm.razorpay_service.gateway',side_effect=CheckoutUnavailable('Uncertain')) as gateway:
            self.assertEqual(self.client.post(self.endpoint(order,'start'),{},format='json').status_code,503)
            self.assertEqual(self.client.post(self.endpoint(order,'start'),{},format='json').status_code,409)
            gateway.assert_called_once()
        self.assertEqual(RazorpayAttempt.objects.get().state,'CREATING')
        record=Allocation.objects.get()
        self.assertFalse(release_expired_reservation(self.org.pk,record.pk))
        self.product.refresh_from_db(); self.assertEqual(self.product.stock,3)

    def test_customer_cannot_start_or_verify_another_customer_order(self):
        order=self.reserve(); self.start(order)
        self.client.force_authenticate(self.make_customer('checkout-other'))
        with patch('crm.razorpay_service.gateway') as gateway:
            for action,body in [('start',{}),('verify',self.callback()),('reconcile',{})]:
                self.assertEqual(self.client.post(self.endpoint(order,action),body,format='json').status_code,404)
            gateway.assert_not_called()

    @override_settings(RAZORPAY_KEY_ID='rzp_live_not_allowed')
    def test_live_key_fails_closed(self):
        self.assertFalse(self.client.get('/api/storefront/account/payments/capabilities/').data['test_enabled'])
        self.assertEqual(self.send(self.body(payment_method='UPI')).status_code,503)
        self.assertFalse(Allocation.objects.exists())

    def test_lost_callback_reconciles_from_authenticated_provider_fetch(self):
        order=self.reserve(); self.start(order)
        with patch('crm.razorpay_service.gateway',side_effect=[{'count':1,'items':[self.captured()]},self.captured()]) as gateway:
            result=self.client.post(self.endpoint(order,'reconcile'),{},format='json')
            self.assertEqual(result.status_code,200,result.data)
            self.assertTrue(result.data['paid']); self.assertEqual(gateway.call_count,2)
        self.assertEqual(Allocation.objects.get().state,'COMMITTED')

    def test_authorized_not_captured_requires_reconciliation(self):
        order=self.reserve(); self.start(order)
        with patch('crm.razorpay_service.gateway',return_value={'count':1,'items':[self.captured(status='authorized',captured=False)]}):
            result=self.client.post(self.endpoint(order,'reconcile'),{},format='json')
            self.assertEqual(result.status_code,409,result.data)
        self.assertEqual(Allocation.objects.get().state,'HELD')

    def test_cod_unchanged(self):
        with patch('crm.razorpay_service.gateway') as gateway:
            result=self.send()
            self.assertEqual(result.status_code,201,result.data)
            self.assertEqual(result.data['status'],'CONFIRMED')
            gateway.assert_not_called()
        self.assertFalse(RazorpayAttempt.objects.exists())


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL checkout locks')
@override_settings(DEBUG=True, SECURE_CHECKOUT_ENABLED=True, CHECKOUT_RESERVATION_TEST_MODE=False,
    PRODUCT_CREATE_APPROVAL_REQUIRED=True, COUPON_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False,
    RAZORPAY_TEST_ENABLED=True, RAZORPAY_KEY_ID='rzp_test_fixture', RAZORPAY_KEY_SECRET='fixture-only')
class RazorpayConcurrencyTests(CheckoutFixtures, TransactionTestCase):
    client_class = APIClient
    reserve = RazorpayCheckoutTests.reserve
    endpoint = RazorpayCheckoutTests.endpoint
    create_reply = RazorpayCheckoutTests.create_reply
    start = RazorpayCheckoutTests.start
    callback = RazorpayCheckoutTests.callback
    captured = RazorpayCheckoutTests.captured

    def race(self, order, action, body):
        barrier = Barrier(2, timeout=15)
        def worker():
            close_old_connections()
            try:
                client = APIClient(); client.force_authenticate(self.customer); barrier.wait()
                return client.post(self.endpoint(order,action),body,format='json').status_code
            finally:
                connections.close_all()
        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker) for _ in range(2)]
            return sorted(f.result(timeout=30) for f in futures)

    def test_concurrent_start_creates_one_gateway_order(self):
        order = self.reserve()
        with patch('crm.razorpay_service.gateway',return_value=self.create_reply(order)) as gateway:
            self.assertIn(self.race(order,'start',{}),([200,200],[200,409]))
            gateway.assert_called_once()
        self.assertEqual(RazorpayAttempt.objects.count(),1)

    def test_concurrent_capture_commits_only_once(self):
        order = self.reserve(); self.start(order)
        with patch('crm.razorpay_service.gateway',return_value=self.captured()):
            self.assertEqual(self.race(order,'verify',self.callback()),[200,200])
        self.assertEqual(Allocation.objects.get().state,'COMMITTED')
        self.assertEqual(AuditLog.objects.filter(entity_type='Order',action='UPDATE').count(),1)
        self.assertEqual(StockMovement.objects.count(),1)
