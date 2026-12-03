import { COOKIE_SCOPE_KEY, cookieRequestBody, isCookieEndpoint, normaliseCookieSession, withBrowserAuthLock } from "./browserRefresh.js";
import { createScopedRefresh } from "./sessionScope.js";
import { rateLimitError } from "./rateLimitError.js";

const rawBaseUrl = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";
export const API_BASE_URL = rawBaseUrl.replace(/\/+$/, "");
export const AUTH_MODE = import.meta.env.PROD
  ? "api"
  : String(
      import.meta.env.VITE_AUTH_MODE || "api"
    ).trim().toLowerCase();

export const isApiAuthEnabled = AUTH_MODE === "api";

export const BROWSER_REFRESH_COOKIE = String(import.meta.env.VITE_AUTH_REFRESH_COOKIE || "false").toLowerCase() === "true";
let memoryAccess = null;

export const API_ACCESS_TOKEN_KEY = "techgear_api_access_v1";
export const API_REFRESH_TOKEN_KEY = "techgear_api_refresh_v1";


function apiUrl(path) {
  const normalisedPath = String(path || "").startsWith("/") ? String(path) : `/${path}`;
  return `${API_BASE_URL}${normalisedPath}`;
}

async function parseResponse(response) {
  const text = await response.text();
  if (!text) return null;
  try {
    return JSON.parse(text);
  } catch {
    return { detail: text };
  }
}

function messageFromPayload(payload, fallback) {
  if (!payload) return fallback;
  if (typeof payload.detail === "string") return payload.detail;
  if (typeof payload.message === "string") return payload.message;
  if (typeof payload.error === "string") return payload.error;

  const firstField = Object.entries(payload).find(([, value]) => Array.isArray(value) && value.length);
  if (firstField) return `${firstField[0]}: ${firstField[1][0]}`;

  const firstString = Object.entries(payload).find(([, value]) => typeof value === "string");
  if (firstString) return firstString[1];
  return fallback;
}

export async function authJsonRequest(path, options = {}) {
  if (BROWSER_REFRESH_COOKIE && isCookieEndpoint(path)) {
    return withBrowserAuthLock(async () => {
      let csrf;
      try {
        const response = await fetch(apiUrl('/api/auth/csrf/'), {
          credentials: 'include', cache: 'no-store', redirect: 'error', headers: { Accept: 'application/json' },
        });
        csrf = await response.json();
        if (!response.ok || csrf?.mode !== 'refresh-cookie' || typeof csrf.csrf_token !== 'string') {
          throw new Error('Backend browser cookie mode is not enabled or HTTPS is required.');
        }
      } catch (cause) {
        const error = new Error('Could not initialize secure browser authentication. Check API URL, HTTPS and cookie configuration.', { cause });
        error.status = 0;
        throw error;
      }
      const payload = await jsonRequest(path, { ...options, body: cookieRequestBody(path, options.body), csrf: csrf.csrf_token });
      return path === '/api/auth/logout/' ? payload : normaliseCookieSession(payload);
    });
  }
  return jsonRequest(path, options);
}

async function jsonRequest(path, { method = "GET", body, accessToken, signal, actionOtp, idempotencyKey, csrf } = {}) {
  const headers = { Accept: "application/json" };
  const isMultipart = typeof FormData !== "undefined" && body instanceof FormData;
  // Let the browser set multipart boundaries for image uploads; JSON remains the default.
  if (body !== undefined && !isMultipart) headers["Content-Type"] = "application/json";
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  if (csrf) headers["X-CSRFToken"] = csrf;
  if (actionOtp) headers["X-Action-OTP"] = actionOtp;
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;

  let response;
  try {
    response = await fetch(apiUrl(path), {
      method,
      headers,
      ...(csrf ? { credentials: "include", cache: "no-store", redirect: "error" } : BROWSER_REFRESH_COOKIE ? { credentials: "omit" } : {}),
      body: body === undefined ? undefined : (isMultipart ? body : JSON.stringify(body)),
      signal,
    });
  } catch (error) {
    const networkError = new Error(
      "Could not connect to Django. Confirm the backend is running at the configured API URL.",
      { cause: error }
    );
    networkError.status = 0;
    throw networkError;
  }

  const payload = await parseResponse(response);
  if (!response.ok) {
    const error = new Error(messageFromPayload(payload, `Request failed (${response.status}).`));
    error.status = response.status;
    error.payload = payload;
    throw rateLimitError(error, response);
  }
  return payload;
}

export async function authBlobRequest(path, { accessToken, signal } = {}) {
 const headers = { Accept: "*/*" };
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  let response;
  try {
    response = await fetch(apiUrl(path), { method: "GET", headers, signal });
  } catch (error) {
    const networkError = new Error("Could not connect to Django to load the protected profile image.", { cause: error });
    networkError.status = 0;
    throw networkError;
  }
  if (!response.ok) {
    let payload = null;
    try { payload = await response.clone().json(); } catch { /* the image endpoint may return a plain-text error */ }
    const detail = messageFromPayload(payload, response.status === 404 ? "No profile image has been uploaded." : `Request failed (${response.status}).`);
    const error = new Error(detail);
    error.status = response.status;
    error.payload = payload;
    throw rateLimitError(error, response);
  }
  return response.blob();
}

export async function loginWithDjango(email, password, lockedRecovery = false) {
  const payload = await authJsonRequest("/api/auth/login/", {
    method: "POST",
    body: { email: String(email || "").trim().toLowerCase(), password, locked_recovery: lockedRecovery === true },
  });

  if (payload?.mfa_required && (payload?.challenge || payload?.recovery_request_submitted || payload?.recovery_completed)) return payload;
  if (!payload?.access || !payload?.refresh) {
    throw new Error("Django login succeeded but did not return both access and refresh tokens.");
  }
  return payload;
}

export async function verifyDjangoMfa(challenge, code, options = {}) {
  const payload = await authJsonRequest("/api/auth/mfa/verify/", { method: "POST", body: { challenge, code, recovery: options.recovery === true, regenerate: options.regenerate === true, assisted: options.assisted === true, recovery_email: options.recovery_email === true, replacement_start: options.replacement_start === true, replacement_email: options.replacement_email === true, replacement_totp: options.replacement_totp === true, ...(options.replacement_totp === true && options.new_password ? { new_password: options.new_password } : {}) } });
  if (payload?.mfa_required && (payload?.challenge || payload?.recovery_request_submitted || payload?.recovery_completed)) return payload;
  if (!payload?.access || !payload?.refresh) throw new Error("Verification did not return a session.");
  return payload;
}

export async function getDjangoCurrentUser(accessToken) {
  return authJsonRequest("/api/auth/me/", { accessToken });
}

export function requestPasswordReset(email) {
  return authJsonRequest("/api/auth/password-reset/request/", {
    method: "POST", body: { email: String(email || "").trim().toLowerCase() },
  });
}

export function confirmPasswordReset(uid, token, password) {
  return authJsonRequest("/api/auth/password-reset/confirm/", {
    method: "POST", body: { uid, token, password },
  });
}

export function verifyEmail(token) {
  return authJsonRequest("/api/auth/verify-email/", {
    method: "POST",
    body: { token },
  });
}

export function resendVerificationEmail(email) {
  return authJsonRequest("/api/auth/resend-verification/", {
    method: "POST",
    body: { email: String(email || "").trim().toLowerCase() },
  });
}

export const refreshDjangoToken = createScopedRefresh({
  read: () => ({refresh: safelyReadSessionStorage(API_REFRESH_TOKEN_KEY)}),
  write: pair => {
    safelyWriteSessionStorage(API_ACCESS_TOKEN_KEY, pair.access);
    safelyWriteSessionStorage(API_REFRESH_TOKEN_KEY, pair.refresh);
  },
  rotate: refresh => authJsonRequest("/api/auth/refresh/", {method: "POST", body: {refresh}}),
});

// Canonical role representation for the frontend is the real Django role name.
// Legacy CRM_* aliases are only kept for compatibility when older demo data is read.
export function mapBackendRole(role) {
  const key = String(role || "").trim().toUpperCase();
  const mapping = {
    ADMIN: "ADMIN",
    CUSTOMER: "CUSTOMER",
    SALES: "SALES",
    MARKETING: "MARKETING",
    SUPPORT: "SUPPORT",
    MANAGEMENT: "MANAGEMENT",
    ANALYST: "ANALYST",
    FINANCE: "FINANCE",
    OPERATIONS: "OPERATIONS",
    CRM_MANAGER: "SALES",
    SUPPORT_AGENT: "SUPPORT",
    MARKETING_MANAGER: "MARKETING",
    ANALYST_LEGACY: "ANALYST",
  };
  return mapping[key] || null;
}

export function normaliseBackendUser(rawUser) {
  if (!rawUser || rawUser.id === undefined || !rawUser.email) {
    throw new Error(
      "The current-user API returned an unexpected user response."
    );
  }

  if (rawUser.is_active !== true) {
    throw new Error(
      "This account is inactive. Contact your administrator."
    );
  }

  const backendRole = String(rawUser.role || "").trim().toUpperCase();
  const canonicalRole = mapBackendRole(backendRole) || backendRole;

  if (!backendRole) {
    throw new Error(
      "The current-user API response does not include an employee role."
    );
  }

  const email = String(rawUser.email);

  const namePart =
    [rawUser.first_name, rawUser.last_name]
      .filter(Boolean)
      .join(" ")
      .trim() ||
    email.split("@")[0].replace(/[._-]+/g, " ").trim();

  const permissions = Array.isArray(rawUser.permissions)
    ? rawUser.permissions.filter(
        (permission) => typeof permission === "string"
      )
    : Array.isArray(rawUser.crm_permissions)
      ? rawUser.crm_permissions.filter(
          (permission) => typeof permission === "string"
        )
      : [];

  return {
    id: String(rawUser.id),
    email,

    name: namePart
      ? namePart.replace(/\b\w/g, (letter) => letter.toUpperCase())
      : email,

    role: canonicalRole,
    isAuthenticated: true,

    // Keep the real Django role separately for display and auditing.
    backendRole,

    // Never replace missing permissions with role defaults.
    permissions,
    approvalAuthorities: rawUser.approval_authorities && typeof rawUser.approval_authorities === "object" ? rawUser.approval_authorities : {},

    recoveryAuthority: rawUser.recovery_authority || "",
    temporaryAdminExpiresAt: rawUser.temporary_admin_expires_at || null,
    organizationId: rawUser.organization_id ?? null,

    isSuperAdmin:
      rawUser.is_superuser === true ||
      rawUser.is_super_admin === true,

    active: rawUser.is_active === true,
    isDemo: false,
    authProvider: "django",
    dateJoined: rawUser.date_joined || null,
  };
}
export function safelyReadSessionStorage(key) {
  try {
    if (BROWSER_REFRESH_COOKIE) {
      // Remove legacy JWTs during migration, before restoring a browser session.
      window.sessionStorage.removeItem(API_ACCESS_TOKEN_KEY);
      window.sessionStorage.removeItem(API_REFRESH_TOKEN_KEY);
      if (key === API_ACCESS_TOKEN_KEY) return memoryAccess;
      if (key === API_REFRESH_TOKEN_KEY) return window.sessionStorage.getItem(COOKIE_SCOPE_KEY);
    }
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

export function safelyWriteSessionStorage(key, value) {
  try {
    if (BROWSER_REFRESH_COOKIE && key === API_ACCESS_TOKEN_KEY) {
      memoryAccess = value || null;
      return;
    }
    if (BROWSER_REFRESH_COOKIE && key === API_REFRESH_TOKEN_KEY) {
      if (value && !value.startsWith('scope:')) throw new Error('A raw refresh token cannot be persisted in cookie mode.');
      if (value) window.sessionStorage.setItem(COOKIE_SCOPE_KEY, value);
      else window.sessionStorage.removeItem(COOKIE_SCOPE_KEY);
      return;
    }
    if (value) window.sessionStorage.setItem(key, value);
    else window.sessionStorage.removeItem(key);
  } catch {
    throw new Error("Browser session storage is unavailable. Enable site storage and try again.");
  }
}

export function clearApiTokens() {
  memoryAccess = null;
  try {
    window.sessionStorage.removeItem(COOKIE_SCOPE_KEY);
    window.sessionStorage.removeItem(API_ACCESS_TOKEN_KEY);
    window.sessionStorage.removeItem(API_REFRESH_TOKEN_KEY);
  } catch {
    // The in-memory React state will still be cleared by AuthContext.
  }
}
