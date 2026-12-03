"""Loopback ingress adapter. The Windows host itself is a trusted boundary."""


def wrap(application, host, secret, allowed_logins):
    def ingress(environ, start_response):
        path = environ.get('PATH_INFO', '')
        login = environ.get('HTTP_TAILSCALE_USER_LOGIN', '').strip().lower()
        permitted = any(path == p or path.startswith(p + '/') for p in (
            '/admin', '/platform-admin', '/platform-security', '/static',
        ))
        if (environ.get('REMOTE_ADDR') != '127.0.0.1'
                or environ.get('HTTP_HOST', '').lower() != host
                or environ.get('HTTP_X_FORWARDED_PROTO') != 'https'
                or login not in allowed_logins or not permitted):
            start_response('404 Not Found', [('Content-Type', 'text/plain'), ('Cache-Control', 'private, no-store')])
            return [b'Not found.']
        # Never forward caller-supplied gateway credentials or proxy metadata.
        for key in list(environ):
            if key.startswith(('HTTP_X_FORWARDED_', 'HTTP_TAILSCALE_')) or key in ('HTTP_FORWARDED', 'HTTP_X_TECHGEAR_ADMIN_GATEWAY', 'HTTP_X_REAL_IP'):
                environ.pop(key, None)
        environ['HTTP_X_TECHGEAR_ADMIN_GATEWAY'] = secret
        environ['wsgi.url_scheme'] = 'https'
        return application(environ, start_response)
    return ingress
