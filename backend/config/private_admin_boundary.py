"""Loopback ingress adapter. The Windows host itself is a trusted boundary."""

IDENTITY_META = 'techgear.tailscale_login'


def wrap(application, host, secret, allowed_logins, role_logins, maintenance=None, approved_devices=False, developer_login=None):
    def ingress(environ, start_response):
        def deny():
            start_response('404 Not Found', [('Content-Type', 'text/plain'), ('Cache-Control', 'private, no-store')])
            return [b'Not found.']

        path = environ.get('PATH_INFO', '')
        login = environ.get('HTTP_TAILSCALE_USER_LOGIN', '').strip().lower()
        prefix = next((p for p in ('/admin', '/platform-admin', '/platform-security', '/static')
                       if path == p or path.startswith(p + '/')), None)
        if (environ.get('REMOTE_ADDR') != '127.0.0.1'
                or environ.get('HTTP_HOST', '').lower() != host
                or environ.get('HTTP_X_FORWARDED_PROTO') != 'https'
                or login not in allowed_logins or prefix is None):
            return deny()
        if maintenance is not None:
            # No concurrent platform operation during root maintenance. An
            # expired window never falls back to ordinary platform access.
            root_gateway = developer_login if approved_devices else maintenance.login
            if (not maintenance.active() or not root_gateway or login != root_gateway
                    or prefix not in ('/admin', '/static')):
                return deny()
            if prefix == '/admin':
                try:
                    maintenance.audit('root_request_admitted', gateway_login=login, method=environ.get('REQUEST_METHOD', ''))
                except OSError:
                    return deny()
        elif prefix == '/admin' or (prefix != '/static' and not approved_devices and role_logins.get(prefix) != login):
            return deny()
        # Never forward caller-supplied gateway credentials or proxy metadata.
        for key in list(environ):
            if key.startswith(('HTTP_X_FORWARDED_', 'HTTP_TAILSCALE_')) or key in ('HTTP_FORWARDED', 'HTTP_X_TECHGEAR_ADMIN_GATEWAY', 'HTTP_X_REAL_IP'):
                environ.pop(key, None)
        environ['HTTP_X_TECHGEAR_ADMIN_GATEWAY'] = secret
        environ[IDENTITY_META] = login  # internal WSGI key, not a client HTTP header
        environ['wsgi.url_scheme'] = 'https'
        return application(environ, start_response)
    return ingress
