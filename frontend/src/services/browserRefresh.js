import { sessionScope } from './sessionScope.js';

const COOKIE_PATHS = new Set(['/api/auth/login/', '/api/auth/mfa/verify/', '/api/auth/refresh/', '/api/auth/logout/']);
const SCOPE_PATHS = new Set(['/api/auth/refresh/', '/api/auth/logout/']);
export const COOKIE_SCOPE_KEY = 'techgear_browser_session_scope_v1';
export const isCookieEndpoint = path => COOKIE_PATHS.has(path);

export function cookieRequestBody(path, body) {
  if (!SCOPE_PATHS.has(path)) return body;
  const marker = body?.refresh;
  if (typeof marker !== 'string' || !marker.startsWith('scope:') || !sessionScope(marker)) {
    throw new Error('Browser session missing. Please sign in again.');
  }
  return { session_scope: sessionScope(marker) };
}

// Only an opaque account/session hint is retained; it cannot authorize a request.
export function normaliseCookieSession(payload) {
  if (payload?.mfa_required && !payload.access && !payload.refresh) return payload;
  const scope = sessionScope(payload?.access);
  if (!scope || typeof payload.access !== 'string' || payload.access.startsWith('scope:') ||
      payload.session_scope !== scope || Object.hasOwn(payload, 'refresh')) {
    throw new Error('Unexpected browser session response. Check matching backend and frontend cookie settings.');
  }
  return { ...payload, refresh: `scope:${scope}` };
}

// Cookies are shared across tabs. Serialize all browser authentication writes,
// not only refresh, so late Set-Cookie responses cannot overwrite a newer login.
export function withBrowserAuthLock(work, locks = globalThis.navigator?.locks) {
  if (!locks || typeof locks.request !== 'function') {
    return Promise.reject(new Error('Cookie authentication requires a secure browser context with Web Locks.'));
  }
  return locks.request('techgear-browser-auth-v1', { mode: 'exclusive' }, work);
}
