from django.http import HttpResponse, JsonResponse
from django.test import RequestFactory, SimpleTestCase

from config.response_security import ResponseSecurityMiddleware


class ResponseSecurityTests(SimpleTestCase):
    def test_json_api_denies_active_content_and_framing(self):
        response = ResponseSecurityMiddleware(lambda request: JsonResponse({'ok': True}))(RequestFactory().get('/api/test/'))
        self.assertIn("default-src 'none'", response['Content-Security-Policy'])
        self.assertIn("frame-ancestors 'none'", response['Content-Security-Policy'])
        self.assertEqual(response['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(response['X-Frame-Options'], 'DENY')

    def test_admin_and_browsable_html_are_not_given_json_script_policy(self):
        for path in ('/admin/', '/api/test/'):
            response = ResponseSecurityMiddleware(lambda request: HttpResponse('html'))(RequestFactory().get(path))
            self.assertNotIn("default-src 'none'", response.get('Content-Security-Policy', ''))
            self.assertEqual(response['X-Frame-Options'], 'DENY')

    def test_existing_headers_are_preserved(self):
        def view(request):
            return HttpResponse('ok', headers={'Referrer-Policy': 'no-referrer'})
        response = ResponseSecurityMiddleware(view)(RequestFactory().get('/api/'))
        self.assertEqual(response['Referrer-Policy'], 'no-referrer')
