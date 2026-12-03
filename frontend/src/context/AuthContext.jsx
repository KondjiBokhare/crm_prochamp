import { sameSession } from "../services/sessionScope.js";
import { isTransientSessionError } from "../services/rateLimitError.js";
import {
  createContext,
  useContext,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import RecoveryCodesDialog from "../components/auth/RecoveryCodesDialog";
import { DEMO_USERS } from "../auth/demoUsers";
import { normalizeRoleName } from "../auth/roles";
import {
  getStaffUserById,
  clearManagedStaffDemoData,
} from "../services/staffUserService";
import {
  API_ACCESS_TOKEN_KEY,
  API_REFRESH_TOKEN_KEY,
  clearApiTokens,
  getDjangoCurrentUser,
  isApiAuthEnabled,
  loginWithDjango,
  verifyDjangoMfa,
  normaliseBackendUser,
  refreshDjangoToken,
  safelyReadSessionStorage,
  safelyWriteSessionStorage,
  authJsonRequest,
  authBlobRequest,
} from "../services/authApi";

const AuthContext = createContext(null);
const DEMO_SESSION_KEY = "techgear_demo_session_v1";

function clearLegacyAuthStorage() {
  clearManagedStaffDemoData();

  try {
    localStorage.removeItem(DEMO_SESSION_KEY);
  } catch {
    // Ignore unavailable browser storage.
  }
}

const isStorefrontAuthEnabled = String(import.meta.env.VITE_STOREFRONT_AUTH_MODE || "demo").trim().toLowerCase() === "api";

function readSavedDemoUser() {
  try {
    const raw = localStorage.getItem(DEMO_SESSION_KEY);
    if (!raw) return null;

    const parsed = JSON.parse(raw);
    if (!parsed || typeof parsed !== "object" || !parsed.id || !parsed.role) {
      localStorage.removeItem(DEMO_SESSION_KEY);
      return null;
    }

    const role = String(parsed.role).toUpperCase();
    if (role !== "CUSTOMER") {
      const staffAccount = getStaffUserById(parsed.id, DEMO_USERS);
      if (!staffAccount || !staffAccount.active) {
        localStorage.removeItem(DEMO_SESSION_KEY);
        return null;
      }
      return { ...parsed, ...staffAccount, role: staffAccount.role };
    }
    return { ...parsed, role };
  } catch {
    return null;
  }
}


function readInitialUser() {
  if (import.meta.env.PROD || isApiAuthEnabled) {
    return null;
  }

  return readSavedDemoUser();
}

function saveApiTokens(tokens) {
  if (!tokens?.access || !tokens?.refresh || !sameSession(tokens.access, tokens.refresh)) {
    throw new Error("The authentication API did not return a complete token pair.");
  }
  safelyWriteSessionStorage(API_ACCESS_TOKEN_KEY, tokens.access);
  safelyWriteSessionStorage(API_REFRESH_TOKEN_KEY, tokens.refresh);
}

export function AuthProvider({ children }) {
  const authGeneration = useRef(0);
  const [user, setUser] = useState(readInitialUser);
  const [accessToken, setAccessToken] = useState(() =>
    isApiAuthEnabled ? safelyReadSessionStorage(API_ACCESS_TOKEN_KEY) : null
  );
  const [isInitializing, setIsInitializing] = useState(() =>
    Boolean(isApiAuthEnabled && (safelyReadSessionStorage(API_ACCESS_TOKEN_KEY) || safelyReadSessionStorage(API_REFRESH_TOKEN_KEY)))
  );
  const [authError, setAuthError] = useState("");
  const [recoveryNotice, setRecoveryNotice] = useState(null);
  useEffect(() => {
  if (import.meta.env.PROD || isApiAuthEnabled) {
    clearLegacyAuthStorage();
  }
}, []);


  // Restore a real Django CRM session after browser refresh. Customer storefront demo
  // login remains separate until the backend provides a dedicated customer role/flow.
  useEffect(() => {
    if (!isApiAuthEnabled) {
      setIsInitializing(false);
      return undefined;
    }

    const storedAccess = safelyReadSessionStorage(API_ACCESS_TOKEN_KEY);
    const storedRefresh = safelyReadSessionStorage(API_REFRESH_TOKEN_KEY);
    if (!storedAccess && !storedRefresh) {
      setIsInitializing(false);
      return undefined;
    }

    let cancelled = false;
    const generation = authGeneration.current;
    const restoreSession = async () => {
      try {
        let access = storedAccess;
        let rawUser = null;
        if (storedAccess && storedRefresh && !sameSession(storedAccess, storedRefresh)) throw new Error("Stored session is inconsistent.");

        if (access) {
          try {
            rawUser = await getDjangoCurrentUser(access);
          } catch (error) {
            if (error.status !== 401) throw error;
            access = null;
          }
        }

        if (!access) {
          if (!storedRefresh) throw new Error("Your session expired. Please sign in again.");
          const refreshed = await refreshDjangoToken(storedRefresh);
          access = refreshed?.access;
          if (!access || !sameSession(storedRefresh, access)) throw new Error("Invalid refresh response.");
          rawUser = await getDjangoCurrentUser(access);
        }

        const normalised = normaliseBackendUser(rawUser);
        if (!cancelled && authGeneration.current === generation && safelyReadSessionStorage(API_ACCESS_TOKEN_KEY) === access) {
          setAccessToken(access);
          setUser(normalised);
          setAuthError("");
        }
      } catch (error) {
        if (!cancelled && authGeneration.current === generation) {
          setAccessToken(null);
          setUser(null);
          setAuthError(isTransientSessionError(error)
            ? `${error.message || "Session verification is temporarily unavailable."} Reload when the service is available.`
            : "Your session could not be restored. Please sign in again.");
        }
        if (!cancelled && authGeneration.current === generation && !isTransientSessionError(error) && (sameSession(storedRefresh, safelyReadSessionStorage(API_REFRESH_TOKEN_KEY)) || safelyReadSessionStorage(API_ACCESS_TOKEN_KEY) === storedAccess)) clearApiTokens();
      } finally {
        if (!cancelled && authGeneration.current === generation) setIsInitializing(false);
      }
    };

    restoreSession();
    return () => { cancelled = true; };
  }, []);

  // Demo login is retained for the customer storefront. Real staff login must use loginWithBackend.
  const login = useCallback((userData) => {
    const role = String(userData?.role || "CUSTOMER").toUpperCase();
    if (import.meta.env.PROD || isApiAuthEnabled) {
  throw new Error(
    "Demo authentication is disabled. Please sign in using the Django API."
  );
}

    authGeneration.current += 1;
    clearApiTokens();
    setAccessToken(null);
    const nextUser = { ...userData, role, isAuthenticated: true };
    setUser(nextUser);
    setAuthError("");
    try {
      localStorage.setItem(DEMO_SESSION_KEY, JSON.stringify(nextUser));
    } catch (error) {
      console.warn("Could not persist demo session:", error);
    }
    return nextUser;
  }, []);

  const loginWithBackend = useCallback(async (email, password, verification = null, lockedRecovery = false) => {
    if (!isApiAuthEnabled) {
      throw new Error("Real Django authentication is disabled. Set VITE_AUTH_MODE=api and restart Vite.");
    }
    const generation = ++authGeneration.current;
    setIsInitializing(false);
    clearApiTokens();
    setAccessToken(null);
    setUser(null);
    setAuthError("");
    setRecoveryNotice(null);
    const tokens = verification
      ? await verifyDjangoMfa(verification.challenge, verification.code, verification)
      : await loginWithDjango(email, password, lockedRecovery);
    if (authGeneration.current !== generation) throw new Error("Sign-in changed.");
    if (tokens.mfa_required) return tokens;

    try {
      const rawUser = await getDjangoCurrentUser(tokens.access);
      const normalised = normaliseBackendUser(rawUser);
      if (authGeneration.current !== generation) throw new Error("Sign-in changed.");
      saveApiTokens(tokens);

// Shared login supports both customers and CRM staff.
// The login page redirects users according to their role.
try {
  localStorage.removeItem(DEMO_SESSION_KEY);
} catch {
  // Ignore unavailable storage.
}
      setAccessToken(tokens.access);
      setUser(normalised);
      if (Array.isArray(tokens.recovery_codes)) setRecoveryNotice({ codes: tokens.recovery_codes });
      else if (tokens.recovery_used) setRecoveryNotice({ remaining: tokens.recovery_remaining });
      setAuthError("");
      return normalised;
    } catch (error) {
      if (authGeneration.current === generation) { clearApiTokens(); setAccessToken(null); setUser(null); }
      throw error;
    }
  }, []);

  const loginWithCustomerBackend = useCallback(async (email, password) => {
    if (!isApiAuthEnabled || !isStorefrontAuthEnabled) {
      throw new Error("Storefront API login is disabled. Set VITE_STOREFRONT_AUTH_MODE=api and VITE_AUTH_MODE=api, then restart Vite.");
    }
    const generation = ++authGeneration.current;
    setIsInitializing(false);
    clearApiTokens();
    setAccessToken(null);
    setUser(null);
    setAuthError("");
    const tokens = await loginWithDjango(email, password);
    if (tokens.mfa_required) throw new Error("Use the shared sign-in page to complete verification.");
    try {
      const rawUser = await getDjangoCurrentUser(tokens.access);
      const normalised = normaliseBackendUser(rawUser);
      if (normalised.role !== "CUSTOMER") {
        throw new Error("This account is for CRM staff. Please use the CRM sign-in page.");
      }
      if (authGeneration.current !== generation) throw new Error("Sign-in changed.");
      saveApiTokens(tokens);
      try { localStorage.removeItem(DEMO_SESSION_KEY); } catch { /* ignore */ }
      setAccessToken(tokens.access);
      setUser(normalised);
      setAuthError("");
      return normalised;
    } catch (error) {
      if (authGeneration.current === generation) { clearApiTokens(); setAccessToken(null); setUser(null); }
      throw error;
    }
  }, []);

  const registerCustomerWithBackend = useCallback(async ({ firstName, lastName, email, password, turnstileToken }) => {
    if (!isApiAuthEnabled || !isStorefrontAuthEnabled) {
      throw new Error("Storefront API registration is disabled. Set VITE_STOREFRONT_AUTH_MODE=api and VITE_AUTH_MODE=api, then restart Vite.");
    }
    // The account starts inactive until the emailed verification link is opened,
    // so there is nothing to log in with yet.
    await authJsonRequest("/api/auth/register/", {
      method: "POST",
      body: {
        first_name: String(firstName || "").trim(),
        last_name: String(lastName || "").trim(),
        email: String(email || "").trim().toLowerCase(),
        password,
        turnstile_token: turnstileToken,
      },
    });
  }, []);

  const refreshCurrentUser = useCallback(async () => {
    if (!isApiAuthEnabled) return user;
    const token = accessToken || safelyReadSessionStorage(API_ACCESS_TOKEN_KEY);
    if (!token) return user;
    const rawUser = await getDjangoCurrentUser(token);
    const normalised = normaliseBackendUser(rawUser);
    if (!sameSession(token, safelyReadSessionStorage(API_ACCESS_TOKEN_KEY))) throw new Error("Session changed.");
    setUser(normalised);
    return normalised;
  }, [accessToken, user]);

  const logout = useCallback(() => {
    const generation = ++authGeneration.current;
    setIsInitializing(false);
    setRecoveryNotice(null);
    const refresh = safelyReadSessionStorage(API_REFRESH_TOKEN_KEY);
    setUser(null);
    setAccessToken(null);
    setAuthError("");
    clearApiTokens();
    clearLegacyAuthStorage();
    // Revoke the server session, not just the browser's token copies.
    if (refresh && isApiAuthEnabled) {
      return authJsonRequest("/api/auth/logout/", {
        method: "POST", body: { refresh },
      }).catch(() => {
        if (authGeneration.current === generation) setAuthError("Signed out locally, but server revocation could not be confirmed.");
      });
    }
    return Promise.resolve();
  }, []);

  const hasRole = useCallback((allowedRoles) => {
    if (!user?.role) return false;
    if (!allowedRoles || allowedRoles.length === 0) return true;
    const currentRole = normalizeRoleName(user.role);
    return allowedRoles
      .map((role) => normalizeRoleName(role))
      .includes(currentRole);
  }, [user]);

  const protectedRequest = useCallback(async (request, path, options = {}) => {
    if (!isApiAuthEnabled) throw new Error("Authenticated API requests require VITE_AUTH_MODE=api.");
    const generation = authGeneration.current;
    const expected = accessToken;
    const current = () => safelyReadSessionStorage(API_ACCESS_TOKEN_KEY);
    const assertCurrent = () => {
      if (generation !== authGeneration.current || !sameSession(expected, current())) throw new Error("Session changed. Sign in again.");
    };
    assertCurrent();
    let token = current();
    const requestOnce = async value => {
      assertCurrent();
      const result = await request(path, { ...options, accessToken: value });
      assertCurrent();
      return result;
    };
    try {
      return await requestOnce(token);
    } catch (error) {
      if (error.status !== 401) throw error;
      assertCurrent();
      // Another request may already have rotated the pair while this one ran.
      if (current() !== token) return requestOnce(current());
      const refresh = safelyReadSessionStorage(API_REFRESH_TOKEN_KEY);
      if (!sameSession(expected, refresh)) {
        logout();
        throw new Error("Your session expired. Please sign in again.", { cause: error });
      }
      try {
        const refreshed = await refreshDjangoToken(refresh);
        assertCurrent();
        token = current();
        if (!sameSession(refreshed.access, token)) throw new Error("Session changed during refresh.", { cause: error });
        setAccessToken(token);
      } catch (refreshError) {
        if (!isTransientSessionError(refreshError) && generation === authGeneration.current && safelyReadSessionStorage(API_REFRESH_TOKEN_KEY) === refresh) logout();
        throw refreshError;
      }
      return requestOnce(token);
    }
  }, [accessToken, logout]);

  const authenticatedRequest = useCallback((path, options) => protectedRequest(authJsonRequest, path, options), [protectedRequest]);
  const authenticatedBlobRequest = useCallback((path, options) => protectedRequest(authBlobRequest, path, options), [protectedRequest]);

  const value = useMemo(
    () => ({
      user,
      login,
      loginWithBackend,
      loginWithCustomerBackend,
      registerCustomerWithBackend,
      refreshCurrentUser,
      logout,
      hasRole,
      isAuthenticated: Boolean(user),
      isCrmUser: Boolean(user && user.role !== "CUSTOMER"),
      isInitializing,
      authError,
      accessToken,
      authenticatedRequest,
      authenticatedBlobRequest,
      isApiAuthEnabled,
      isStorefrontAuthEnabled,
    }),
    [user, login, loginWithBackend, loginWithCustomerBackend, registerCustomerWithBackend, refreshCurrentUser, logout, hasRole, isInitializing, authError, accessToken, authenticatedRequest, authenticatedBlobRequest],
  );

  return <AuthContext.Provider value={value}>{children}{user && recoveryNotice && <RecoveryCodesDialog notice={recoveryNotice} onClose={() => setRecoveryNotice(null)} />}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}

export { DEMO_SESSION_KEY };
