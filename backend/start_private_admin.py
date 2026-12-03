"""Run only after the documented readiness and network checks."""
from waitress import serve
from config.private_admin_wsgi import application

if __name__ == '__main__':
    serve(application, host='127.0.0.1', port=8765, threads=4,
          clear_untrusted_proxy_headers=False, expose_tracebacks=False,
          max_request_body_size=10 * 1024 * 1024)
