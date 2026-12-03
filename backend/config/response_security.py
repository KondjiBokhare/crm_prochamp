"""Response headers at the API boundary; do not change admin templates' script policy."""

BASELINE = "base-uri 'none'; object-src 'none'; frame-ancestors 'none'; script-src-attr 'none'"


class ResponseSecurityMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        response = self.get_response(request)
        response.setdefault('X-Content-Type-Options', 'nosniff')
        response.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
        response.setdefault('X-Frame-Options', 'DENY')
        if request.path_info == '/api' or request.path_info.startswith('/api/'):
            # JSON responses need no active content. Browsable API HTML retains
            # its existing assets; the baseline still forbids framing/objects.
            content_type = response.get('Content-Type', '').split(';', 1)[0].strip().lower()
            policy = BASELINE if content_type == 'text/html' else BASELINE + "; default-src 'none'; form-action 'none'"
            response.setdefault('Content-Security-Policy', policy)
        return response
