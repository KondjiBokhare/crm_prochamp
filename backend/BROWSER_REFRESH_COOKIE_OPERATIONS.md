# Browser refresh cookie rollout

This is a deliberately opt-in transport change, not a new authentication mechanism. Access JWTs remain short-lived, session-bound bearer credentials; no API accepts a refresh cookie as an access credential. MFA, tenant permission checks, replay revocation, session management and action quotas remain unchanged.

## Local enablement

1. Apply the session replay containment patch first, then this patch. No model or migration changes.
2. Set `LOCAL_BROWSER_REFRESH_COOKIE_ENABLED=true` in `backend/.env` (only isolated local settings). Set `VITE_AUTH_REFRESH_COOKIE=true` and `VITE_API_BASE_URL=http://127.0.0.1:8000` in `frontend/.env`. Preserve other variables. Restart both processes. Use **http://127.0.0.1:5173** throughout, not `localhost` or a second frontend origin.
3. Sign in again. Old browser JWT storage is removed in cookie mode. Revoke old staff sessions via Organization Admin if they may have been exposed; switching transport alone does not invalidate all previously issued credentials.
4. DevTools > Storage: the API's `techgear_refresh_local` cookie is HttpOnly, SameSite=Strict, host-only, path `/api/auth/`. It is not Secure in this isolated HTTP development configuration. The tab's sessionStorage contains only `techgear_browser_session_scope_v1` (a non-secret account/session hint), not the access or refresh JWT. Access JWTs remain in JavaScript memory and are transmitted using the Authorization header.
5. Verify normal sign-in, customer email OTP, staff TOTP, recovery flows, reload, refresh and logout. In Network, cookie-mode login and verification responses contain `access` and `session_scope`, never `refresh`; `/api/auth/refresh/` accepts only `session_scope` JSON and uses the HttpOnly cookie. Login/MFA/refresh/logout require Django CSRF token and trusted origin checks. CSRF bootstrap response is non-cacheable. The CSRF secret is rotated on successful sign-in/logout.
6. Use two tabs on the same frontend origin. Duplicate-tab refreshes are serialized by Web Locks. Changing accounts in one tab makes a stale tab's refresh/logout fail rather than operating on the new account. Existing valid bearer access in the old tab can still work for its original session until expiry or server-side revocation. A tab without the scope hint must explicitly sign in; cookie possession alone is not used to silently adopt a session.

## Production deployment gate

Do not enable this against a cross-site Netlify/Render frontend/API pair. SameSite=Strict cookies require same-site HTTPS, e.g. one canonical frontend and API under the same registrable domain, or a correctly configured same-origin reverse proxy. Cookies are host-only. The proxy must preserve Set-Cookie, correct host/origin and HTTPS semantics, and must not cache authentication responses. Avoid frontend origin aliases: browser Web Locks coordinate only within one origin. The browser needs a secure context with Web Locks (loopback is allowed in development).

After staging verification, set `BROWSER_REFRESH_COOKIE_ENABLED=true` on Django and `VITE_AUTH_REFRESH_COOKIE=true` in the frontend build. Use the actual HTTPS API base URL. For cross-origin same-site deployment, configure exact HTTPS frontend origin in both `CORS_ALLOWED_ORIGINS` and `CSRF_TRUSTED_ORIGINS`; never use a wildcard. Production cookie mode requires `request.is_secure()` and emits a Secure, HttpOnly, SameSite=Strict `__Secure-techgear_refresh` cookie. Local insecure cookie settings are not for production. Cookie mode blocks raw refresh-token JSON requests; integrations relying on the old refresh endpoint must be migrated before enablement. Flags must match on frontend and backend. Do not enable production until browser tests on the real deployment pass.

## Verification

With local cookie flag off, run existing legacy and new cookie integration tests (new tests override the flag independently):

```bash
LOCAL_BROWSER_REFRESH_COOKIE_ENABLED=false python manage.py test accounts.test_browser_refresh accounts.test_session_security accounts.test_mfa_login accounts.test_customer_email_login accounts.test_staff_session_management --settings=config.local_postgres_settings -v 1
```

Use `node --test`, `npx eslint . --quiet` and `npm run build` in frontend. The new regression tests exercise session scope normalization, rejection of raw refresh JSON, MFA challenges, scoped concurrency and Web Locks availability. Django tests exercise CSRF using APIClient(enforce_csrf_checks=True), cookie flags, rotation, replay, stale tab rejection, staff and customer MFA, and HTTPS enforcement. Actual browser cookie and CORS behavior must be tested separately.

## Limitations and rollback

- HttpOnly prevents JavaScript reading the refresh cookie directly, not XSS executing same-origin actions or obtaining a current access token. CSP, input sanitization, trusted scripts and server-side authorization remain necessary. This is not sender-constrained authentication. Old stolen refresh credentials remain bearer credentials until revoked/expired.
- Same-origin scripts can call the refresh endpoint with CSRF and the scope hint. CSRF prevents cross-site forgery; it is not an XSS defense. Lost refresh responses can still trigger fail-closed replay revocation. A failed logout cannot confirm server revocation; use server-side session management if needed.
- Browser cookie mode is not enabled automatically. Rollback both flags together only after operational review and revoke affected sessions; explicitly sign in again. Do not treat the legacy browser-token mode as equally safe. Previously issued cookies are ignored by the legacy transport; revoke sessions if rolling back. No automatic data deletion or migration is performed.
