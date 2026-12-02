import { rateLimitError } from "./rateLimitError.js";

const rawBaseUrl = import.meta.env.VITE_API_BASE_URL || "http://127.0.0.1:8000";
export const API_BASE_URL = rawBaseUrl.replace(/\/+$/, "");
export const AUTH_MODE = import.meta.env.PROD
  ? "api"
  : String(
      import.meta.env.VITE_AUTH_MODE || "api"
    ).trim().toLowerCase();

export const isApiAuthEnabled = AUTH_MODE === "api";

export const API_ACCESS_TOKEN_KEY = "techgear_api_access_v1";
export const API_REFRESH_TOKEN_KEY = "techgear_api_refresh_v1";

let refreshInFlight = null;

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

export async function authJsonRequest(path, { method = "GET", body, accessToken, signal, actionOtp, idempotencyKey } = {}) {
  const headers = { Accept: "application/json" };
  const isMultipart = typeof FormData !== "undefined" && body instanceof FormData;
  // Let the browser set multipart boundaries for image uploads; JSON remains the default.
  if (body !== undefined && !isMultipart) headers["Content-Type"] = "application/json";
  if (accessToken) headers.Authorization = `Bearer ${accessToken}`;
  if (actionOtp) headers["X-Action-OTP"] = actionOtp;
  if (idempotencyKey) headers["Idempotency-Key"] = idempotencyKey;

  let response;
  try {
    response = await fetch(apiUrl(path), {
      method,
      headers,
      body: body === undefined ? undefined : (isMultipart ? body : JSON.stringify(body)),
      signal,
    });
  } catch (error) {
    const networkError = new Error(
      "Could not connect to Django. Confirm the backend is running at the configured API URL."
    );
    networkError.cause = error;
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
    const networkError = new Error("Could not connect to Django to load the protected profile image.");
    networkError.cause = error;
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

export function refreshDjangoToken(refreshToken) {
  if (refreshInFlight) return refreshInFlight;

  refreshInFlight = authJsonRequest("/api/auth/refresh/", {
    method: "POST",
    body: { refresh: refreshToken },
  }).finally(() => {
    refreshInFlight = null;
  });

  return refreshInFlight;
}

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
    return window.sessionStorage.getItem(key);
  } catch {
    return null;
  }
}

export function safelyWriteSessionStorage(key, value) {
  try {
    if (value) window.sessionStorage.setItem(key, value);
    else window.sessionStorage.removeItem(key);
  } catch {
    throw new Error("Browser session storage is unavailable. Enable site storage and try again.");
  }
}

export function clearApiTokens() {
  try {
    window.sessionStorage.removeItem(API_ACCESS_TOKEN_KEY);
    window.sessionStorage.removeItem(API_REFRESH_TOKEN_KEY);
  } catch {
    // The in-memory React state will still be cleared by AuthContext.
  }
}
