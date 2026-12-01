"""Mocked gateway: no external requests or real payments."""
import hashlib
import hmac
import json
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase, APIClient

from .checkout_service import CheckoutUnavailable, release_unstarted_gateway_reservation
from .models import CheckoutAllocation as Allocation, Order, RazorpayAttempt as Attempt, RazorpayWebhookReceipt as Receipt, StockMovement
from .razorpay_reconciliation import reconcile_batch, process_receipt
from .test_checkout_allocation import CheckoutFixtures, URL

WEBHOOK = '/api/payments/razorpay/webhook/'
SECRET = 'test-webhook-secret-independent-0123456789'


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL checkout locks')
@override_settings(DEBUG=True, SECURE_CHECKOUT_ENABLED=True, CHECKOUT_RESERVATION_TEST_MODE=False,
    PRODUCT_CREATE_APPROVAL_REQUIRED=True, COUPON_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False,
    RAZORPAY_TEST_ENABLED=True, RAZORPAY_KEY_ID='rzp_test_fixture', RAZORPAY_KEY_SECRET='fixture-only',
    RAZORPAY_WEBHOOK_ENABLED=True, RAZORPAY_WEBHOOK_SECRET=SECRET)
class RazorpayReconciliationTests(CheckoutFixtures, APITestCase):
    def reserve(self, start=True, **body):
        reply = self.send(self.body(payment_method='UPI', **body))
        self.assertEqual(reply.status_code, 201, reply.data)
        order = Order.objects.get()
        if start:
            with patch('crm.razorpay_service.gateway', return_value={'id':'order_fixture', 'amount':int(order.amount*100), 'currency':'INR', 'receipt':order.order_number, 'status':'created'}):
                r = self.client.post(URL+order.order_number+'/payment/start/', {}, format='json')
                self.assertEqual(r.status_code, 200, r.data)
        return order

    def captured(self, **changes):
        return {**{'id':'pay_fixture','order_id':'order_fixture','amount':200000,'currency':'INR','status':'captured','captured':True,'amount_refunded':0}, **changes}

    def event_body(self, event='payment.captured', **changes):
        return json.dumps({'event':event,'payload':{'payment':{'entity':self.captured(**changes)}}}).encode()

    def deliver(self, body=None, event_id='evt_fixture', signature=None):
        body = self.event_body() if body is None else body
        if signature is None:
            signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        return APIClient(enforce_csrf_checks=True).post(WEBHOOK, body, content_type='application/json',
            HTTP_X_RAZORPAY_SIGNATURE=signature, HTTP_X_RAZORPAY_EVENT_ID=event_id)

    def old_hold(self):
        record = Allocation.objects.get()
        Allocation.objects.filter(pk=record.pk).update(created_at=timezone.now()-timedelta(minutes=16))
        return record

    def test_signed_event_acknowledges_without_gateway_io_and_deduplicates(self):
        self.reserve()
        with patch('crm.razorpay_service.gateway') as remote:
            self.assertEqual(self.deliver().status_code, 200)
            self.assertEqual(self.deliver().status_code, 200)
            self.assertEqual(self.deliver(event_id='changed_header').status_code, 200)
            remote.assert_not_called()
        self.assertEqual(Receipt.objects.count(), 1)
        self.assertEqual(Allocation.objects.get().state, 'HELD')

    def test_bad_signature_mutated_body_and_conflicting_event_rejected(self):
        body = self.event_body()
        signature = hmac.new(SECRET.encode(), body, hashlib.sha256).hexdigest()
        self.assertEqual(self.deliver(body+b' ', signature=signature).status_code, 403)
        self.assertEqual(self.deliver(signature='0'*64).status_code, 403)
        self.assertFalse(Receipt.objects.exists())
        self.assertEqual(self.deliver(body).status_code, 200)
        self.assertEqual(self.deliver(self.event_body(amount=1)).status_code, 409)
        self.assertEqual(Receipt.objects.count(), 1)

    @override_settings(RAZORPAY_WEBHOOK_ENABLED=False)
    def test_webhook_disabled_fails_closed(self):
        self.assertEqual(self.deliver().status_code, 503)
        self.assertFalse(Receipt.objects.exists())

    def test_event_worker_verifies_provider_capture_only_once(self):
        order = self.reserve()
        # Do not trust amount claimed in the event itself.
        self.assertEqual(self.deliver(self.event_body(amount=1)).status_code, 200)
        with patch('crm.razorpay_service.gateway', return_value=self.captured()) as remote:
            self.assertTrue(process_receipt(Receipt.objects.get().pk))
            self.assertFalse(process_receipt(Receipt.objects.get().pk))
            remote.assert_called_once_with('GET', 'payments/pay_fixture')
        order.refresh_from_db(); self.product.refresh_from_db()
        self.assertEqual((order.status, Allocation.objects.get().state, self.product.stock), ('CONFIRMED','COMMITTED',3))
        self.assertEqual(StockMovement.objects.count(), 1)
        self.assertEqual(Receipt.objects.get().state, 'DONE')

    def test_wrong_capture_and_gateway_timeout_keep_hold_and_retry(self):
        self.reserve(); self.deliver()
        receipt = Receipt.objects.get()
        with patch('crm.razorpay_service.gateway', return_value=self.captured(amount=1)):
            self.assertFalse(process_receipt(receipt.pk))
        Receipt.objects.filter(pk=receipt.pk).update(next_attempt_at=timezone.now()-timedelta(seconds=1))
        with patch('crm.razorpay_service.gateway', side_effect=CheckoutUnavailable('timeout')):
            self.assertFalse(process_receipt(receipt.pk))
        self.assertEqual(Receipt.objects.get().attempts, 2)
        self.assertEqual(Receipt.objects.get().state, 'PENDING')
        self.assertEqual(Allocation.objects.get().state, 'HELD')

    def test_poll_recovers_lost_callback_without_webhook(self):
        self.reserve()
        with patch('crm.razorpay_service.gateway', side_effect=[{'count':1,'items':[self.captured()]}, self.captured()]):
            self.assertEqual(reconcile_batch()['paid'], 1)
        self.assertEqual(Attempt.objects.get().state, 'PAID')
        self.assertEqual(Allocation.objects.get().state, 'COMMITTED')

    def test_failed_payment_never_releases_exposed_hold(self):
        self.reserve(); record = self.old_hold()
        self.assertEqual(self.deliver(self.event_body(event='payment.failed', status='failed')).status_code, 200)
        self.assertFalse(Receipt.objects.exists())
        with patch('crm.razorpay_service.gateway', return_value={'count':1,'items':[self.captured(status='failed')]}):
            counts = reconcile_batch()
        self.assertEqual(counts['released'], 0)
        self.assertFalse(release_unstarted_gateway_reservation(self.org.pk, record.pk))
        self.assertEqual(Allocation.objects.get().state, 'HELD')

    def test_unstarted_hold_expires_and_restores_coupon_and_stock_once(self):
        coupon = self.coupon(); order = self.reserve(start=False, coupon_code='SAVE', expected_total='1900.00')
        record = self.old_hold()
        with patch('crm.razorpay_service.gateway') as remote:
            reply = self.client.post(URL+order.order_number+'/payment/start/', {}, format='json')
            self.assertEqual(reply.status_code, 409)
            self.assertEqual(reconcile_batch()['released'], 1)
            self.assertEqual(reconcile_batch()['released'], 0)
            remote.assert_not_called()
        self.assertFalse(release_unstarted_gateway_reservation(self.org.pk, record.pk))
        self.product.refresh_from_db(); coupon.refresh_from_db(); order.refresh_from_db()
        self.assertEqual((self.product.stock, coupon.used_count, order.status), (5, 0, 'CANCELLED'))
        self.assertEqual(StockMovement.objects.count(), 2)

    def test_unresolved_creation_is_never_released(self):
        order = self.reserve(start=False)
        with patch('crm.razorpay_service.gateway', side_effect=CheckoutUnavailable('timeout')):
            self.assertEqual(self.client.post(URL+order.order_number+'/payment/start/', {}, format='json').status_code, 503)
        record = self.old_hold()
        self.assertEqual(Attempt.objects.get().state, 'CREATING')
        self.assertFalse(release_unstarted_gateway_reservation(self.org.pk, record.pk))
        self.assertEqual(reconcile_batch()['released'], 0)
        self.assertEqual(Allocation.objects.get().state, 'HELD')
