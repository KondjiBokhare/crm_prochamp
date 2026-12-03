// Pure configuration: no browser inputs, no wildcard script or connect sources.
const BASELINE = "base-uri 'none'; object-src 'none'; frame-ancestors 'none'; script-src-attr 'none'";
const TURNSTILE = 'https://challenges.cloudflare.com';
const CHECKOUT = 'https://checkout.razorpay.com';
const RAZORPAY_API = 'https://api.razorpay.com';

function apiOrigin(value) {
  if (typeof value !== 'string' || /[\s\\;,'"*]/.test(value)) throw new Error('Invalid CSP API URL.');
  const url = new URL(value);
  const local = ['127.0.0.1', 'localhost', '[::1]'].includes(url.hostname);
  if (url.username || url.password || url.search || url.hash || (url.protocol !== 'https:' && !(local && url.protocol === 'http:'))) {
    throw new Error('CSP API URL must use HTTPS (or local HTTP), without credentials or query.');
  }
  return url.origin;
}

export function securityHeaders(env = {}) {
  const mode = env.VITE_CSP_MODE || 'report-only';
  if (!['report-only', 'enforce'].includes(mode)) throw new Error('Invalid VITE_CSP_MODE.');
  const origins = [...new Set([
    apiOrigin(env.VITE_API_BASE_URL || 'http://127.0.0.1:8000'),
    ...(env.VITE_DJANGO_API_BASE_URL ? [apiOrigin(env.VITE_DJANGO_API_BASE_URL)] : []),
    ...(env.VITE_FASTAPI_ANALYTICS_BASE_URL ? [apiOrigin(env.VITE_FASTAPI_ANALYTICS_BASE_URL)] : []),
  ])];
  const full = [BASELINE, "default-src 'none'", `script-src 'self' ${TURNSTILE} ${CHECKOUT}`,
    "style-src 'self' 'unsafe-inline'", `img-src 'self' https: data: blob: ${origins.join(' ')}`,
    "font-src 'self' data:", `connect-src 'self' ${origins.join(' ')} ${TURNSTILE} ${CHECKOUT} ${RAZORPAY_API}`,
    `frame-src ${TURNSTILE} ${CHECKOUT} ${RAZORPAY_API}`, "form-action 'self'", "worker-src 'self'", "manifest-src 'self'"].join('; ');
  return {
    'Content-Security-Policy': mode === 'enforce' ? full : BASELINE,
    ...(mode === 'report-only' ? {'Content-Security-Policy-Report-Only': full} : {}),
    'X-Content-Type-Options': 'nosniff',
    'X-Frame-Options': 'DENY',
    'Referrer-Policy': 'strict-origin-when-cross-origin',
    'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
  };
}

export function netlifyHeaders(headers) {
  return '/*\n' + Object.entries(headers).map(([key, value]) => `  ${key}: ${value}`).join('\n') + '\n';
}
