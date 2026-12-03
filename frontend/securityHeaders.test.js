import test from 'node:test';
import assert from 'node:assert/strict';
import { securityHeaders, netlifyHeaders } from './securityHeaders.js';

test('default rollout enforces framing and object restrictions and reports full policy', () => {
  const h = securityHeaders();
  assert.match(h['Content-Security-Policy'], /frame-ancestors 'none'/);
  assert.match(h['Content-Security-Policy-Report-Only'], /default-src 'none'/);
  assert.equal(h['X-Frame-Options'], 'DENY');
  assert.equal(h['X-Content-Type-Options'], 'nosniff');
});
test('enforcement limits script origins and preserves explicit payment and captcha hosts', () => {
  const h = securityHeaders({VITE_CSP_MODE:'enforce', VITE_API_BASE_URL:'https://api.example.com/api'});
  const p = h['Content-Security-Policy'];
  const scripts = p.split('; ').find(d=>d.startsWith('script-src '));
  assert.equal(scripts, "script-src 'self' https://challenges.cloudflare.com https://checkout.razorpay.com");
  assert.match(p, /connect-src[^;]*https:\/\/api\.example\.com/);
  assert.match(p, /frame-src[^;]*https:\/\/api\.razorpay\.com/);
  assert.equal(h['Content-Security-Policy-Report-Only'], undefined);
});
test('invalid modes and unsafe API origins cannot inject policy directives', () => {
  for (const value of ['https://example.com; script-src *','https://u:p@example.com','http://example.com','https://example.com/?token=x','https://*.example.com']) {
    assert.throws(()=>securityHeaders({VITE_API_BASE_URL:value}));
  }
  assert.throws(()=>securityHeaders({VITE_CSP_MODE:'off'}));
});
test('Netlify header artifact contains exact response header names', () => {
  const result = netlifyHeaders(securityHeaders());
  assert.ok(result.startsWith('/*\n  Content-Security-Policy:'));
  assert.match(result, /\n {2}Content-Security-Policy-Report-Only:/);
  assert.match(result, /\n {2}X-Frame-Options: DENY\n/);
});
