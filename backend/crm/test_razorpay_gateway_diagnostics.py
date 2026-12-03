from unittest.mock import Mock, patch
from django.test import SimpleTestCase, override_settings
import requests
from .razorpay_service import gateway, GatewayUnavailable


@override_settings(RAZORPAY_KEY_ID='rzp_test_fixture',RAZORPAY_KEY_SECRET='fixture-secret')
class GatewayDiagnosticsTests(SimpleTestCase):
    def test_refund_idempotency_header_is_scoped_to_refund_post(self):
        response=Mock(status_code=200);response.json.return_value={'id':'rfnd_fixture'}
        with patch('crm.razorpay_service.requests.request',return_value=response) as call:
            gateway('POST','payments/pay_fixture/refund',{'amount':100},refund_idempotency='fixture-key-123')
            self.assertEqual(call.call_args.kwargs['headers'],{'X-Refund-Idempotency':'fixture-key-123'})
            with self.assertRaises(ValueError):gateway('POST','orders',{},refund_idempotency='fixture-key-123')
            self.assertEqual(call.call_count,1)

    def test_provider_diagnostic_is_redacted_and_public_exception_generic(self):
        response=Mock(status_code=400);response.json.return_value={'error':{'reason':'insufficient_balance','description':'private-customer-data'}}
        with patch('crm.razorpay_service.requests.request',return_value=response):
            with self.assertRaises(GatewayUnavailable) as raised:gateway('GET','payments/pay_fixture')
        self.assertEqual(raised.exception.diagnostic,'HTTP_400:insufficient_balance')
        self.assertNotIn('private-customer-data',str(raised.exception))
        self.assertNotIn('insufficient_balance',str(raised.exception))

    def test_timeout_diagnostic_does_not_leak_exception(self):
        with patch('crm.razorpay_service.requests.request',side_effect=requests.Timeout('private-url')):
            with self.assertRaises(GatewayUnavailable) as raised:gateway('GET','payments/pay_fixture')
        self.assertEqual(raised.exception.diagnostic,'NETWORK_TIMEOUT')
        self.assertNotIn('private-url',str(raised.exception))
