"""Opt-in browser transport for refresh tokens. Access JWTs remain bearer-only.

A scope is a non-secret identity hint, never an authentication credential.
Django's CSRF checks are explicit because DRF API views are csrf_exempt.
"""
import json
from functools import wraps

from django.conf import settings
from django.http import JsonResponse
from django.middleware.csrf import CsrfViewMiddleware, get_token, rotate_token
from django.utils import timezone
from django.views.decorators.http import require_GET
from django.views.decorators.cache import never_cache
from rest_framework.response import Response

from .token_service import TokenError, decode_token

COOKIE_PATH = '/api/auth/'


def enabled():
    return getattr(settings, 'BROWSER_REFRESH_COOKIE_ENABLED', False)


def cookie_name():
    return '__Secure-techgear_refresh' if settings.BROWSER_REFRESH_COOKIE_SECURE else 'techgear_refresh_local'


def scope_for(payload):
    return json.dumps([payload['sub'], payload['sid']], separators=(',', ':'))


def refresh_from_request(request):
    return request.COOKIES.get(cookie_name()) if enabled() else request.data.get('refresh')


def _csrf_target(request):
    pass


@require_GET
@never_cache
def browser_csrf(request):
    if not enabled():
        return JsonResponse({'detail': 'Browser refresh cookie mode is disabled.'}, status=404)
    if settings.BROWSER_REFRESH_COOKIE_SECURE and not request.is_secure():
        return JsonResponse({'detail': 'HTTPS is required.'}, status=403)
    return JsonResponse({'mode': 'refresh-cookie', 'csrf_token': get_token(request)})


def _no_store(response):
    response['Cache-Control'] = 'no-store, private'
    return response


def _set_cookie(response, value, max_age):
    response.set_cookie(cookie_name(), value, max_age=max_age, path=COOKIE_PATH,
                        secure=settings.BROWSER_REFRESH_COOKIE_SECURE,
                        httponly=True, samesite='Strict')


def cookie_auth_endpoint(kind):
    """Enforce CSRF before login, challenge completion, rotation or logout."""
    def decorate(view):
        @wraps(view)
        def wrapped(request, *args, **kwargs):
            if not enabled():
                return _no_store(view(request, *args, **kwargs))
            if settings.BROWSER_REFRESH_COOKIE_SECURE and not request.is_secure():
                return _no_store(Response({'detail': 'HTTPS is required.'}, status=403))
            # Do not trust the csrf_exempt flag attached to the DRF outer view.
            check = CsrfViewMiddleware(lambda req: None)
            raw_request = request._request
            # The global middleware normally already loads the cookie secret.
            check.process_request(raw_request)
            if check.process_view(raw_request, _csrf_target, (), {}) is not None:
                return _no_store(Response({'detail': 'CSRF verification failed.'}, status=403))
            if kind in {'refresh', 'logout'}:
                # Never accept a JavaScript-supplied refresh token in cookie mode.
                if not isinstance(request.data, dict) or set(request.data.keys()) != {'session_scope'}:
                    return _no_store(Response({'detail': 'Only session_scope is accepted.'}, status=400))
                try:
                    claims = decode_token(refresh_from_request(request), 'refresh')
                    if request.data.get('session_scope') != scope_for(claims):
                        raise TokenError('Session changed.')
                except (TokenError, KeyError, TypeError, ValueError):
                    # Do not delete cookies on a stale tab's failure: they may
                    # belong to a newer, independent sign-in.
                    return _no_store(Response({'detail': 'Session expired or changed. Sign in again.'}, status=401))
            response = view(request, *args, **kwargs)
            if 200 <= response.status_code < 300:
                if kind == 'logout':
                    _set_cookie(response, '', 0)
                    rotate_token(raw_request)
                elif isinstance(response.data, dict) and 'refresh' in response.data:
                    data = dict(response.data)
                    refresh = data.pop('refresh')
                    claims = decode_token(refresh, 'refresh')
                    data['session_scope'] = scope_for(claims)
                    response.data = data
                    if kind in {'login', 'mfa'}:
                        rotate_token(raw_request)
                    _set_cookie(response, refresh, max(0, claims['exp'] - int(timezone.now().timestamp())))
            return _no_store(response)
        return wrapped
    return decorate
