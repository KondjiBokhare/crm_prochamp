# Browser content security rollout

No database migration or package change. Apply after HttpOnly Browser Refresh Cookie & CSRF Protection.

## Production artifact and staged verification

`npm run build` emits `dist/_headers` (Netlify static hosting). Vite preview uses the same configured response headers. On other static hosts, configure the equivalent response headers at the hosting layer; Django headers do not protect the separately hosted React document. Do not use a CSP meta tag for report-only or frame-ancestors. If a host already has CSP headers, review them together (multiple enforced policies intersect). Development HMR is deliberately not subject to this production CSP.

Default `VITE_CSP_MODE=report-only` enforces base-uri, object-src, frame-ancestors and script-src-attr restrictions and reports the full allowlist to the browser console. No external reporting collector is configured. Set `VITE_API_BASE_URL` to the actual deployed API URL, and include the actual `VITE_DJANGO_API_BASE_URL` and `VITE_FASTAPI_ANALYTICS_BASE_URL` if those optional clients are deployed. Do not use wildcard/script sources or HTTP production APIs. The defaults are intended only for local testing.

```bash
cd frontend
npm run build
npm run preview -- --host 127.0.0.1
# second terminal
curl -I http://127.0.0.1:4173/
```

For cookie-mode login on preview, add the exact preview origin to local CORS and CSRF trusted origins in a local-only test configuration (the current local settings allow 5173 by default); do not weaken production origin checks. Alternatively, deploy a protected staging build on the intended site and test there. Test customer and staff login/MFA, Turnstile, reload, CRM approvals, images/uploads and Razorpay TEST checkout including dismissal and verification. Inspect the document response headers, Console CSP violations and Network requests. Confirm payment gateway dependencies on staging before changing `VITE_CSP_MODE=enforce` and rebuilding/redeploying. Retest in enforced mode. If blocked, review each actual dependency individually; do not add unsafe-inline or unsafe-eval to script-src. HMR continues to use port 5173 without the production policy.

Turnstile documented origins: https://developers.cloudflare.com/turnstile/reference/content-security-policy/. Razorpay script host is taken from the current project loader; checkout/API/frame hosts are candidate allowlist entries and require real test-mode verification, not a guarantee of all gateway features. Netlify header format: https://docs.netlify.com/manage/routing/headers/.

## Remaining limitations

The policy is a host allowlist, not a nonce/hash-based strict CSP. React dynamic styles and checkout styles require a style-src inline exception; HTTPS image hosts and data/blob images are allowed for existing product uploads and profile/MFA images. Review external image hosting and proxying separately; CSP is not a full URL trust or phishing solution. Banner display rejects legacy external destinations and uses /products instead; HTTPS carrier links without embedded credentials remain permitted. These protections are scoped to the touched display paths, not all server input fields. Existing approval and database validation remain unchanged. React text interpolation is escaped; a source scan of frontend/src found no direct uses of dangerouslySetInnerHTML, innerHTML/outerHTML assignment, document.write, eval or new Function outside tests at this snapshot; this is not a comprehensive XSS audit of third-party packages, indirect sinks or backend templates. Django API non-HTML responses have a restrictive CSP; browsable API HTML has only the baseline, and Django admin HTML is not given the full SPA policy. No HSTS change or forced HTTPS redirect is included here (deployment-specific). Report-only violations are not blocked except by the enforced baseline. Cookie mode remains separately opt-in. Browser verification, Django tests and a full Vite build are necessary before production rollout.
