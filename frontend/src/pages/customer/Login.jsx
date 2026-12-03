
import { Link, useLocation, useNavigate } from "react-router-dom";
import { useAuth } from "../../context/AuthContext";
import { authenticateDemoCrmUser } from "../../auth/demoUsers";
import { isApiAuthEnabled } from "../../services/authApi";
import { getPermittedCrmPath } from "../../services/staffUserService";
import {
  Eye,
  EyeOff,
  Mail,
  LockKeyhole,
  ShieldAlert,
  ArrowLeft,
} from "lucide-react";
import { useRef, useState } from "react";

import AuthLayout from "../../components/auth/AuthLayout";
import MfaLoginForm from "../../components/auth/MfaLoginForm";

function Login() {
  const navigate = useNavigate();
  const location = useLocation();

  // Shared authentication for both Customer and CRM Staff.
  const { login, loginWithBackend } = useAuth();

  const [showPassword, setShowPassword] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [mfa, setMfa] = useState(null);
  const lockedRecovery = location.pathname === "/staff-recovery";
  const submitting = useRef(false);

  const getPostLoginPath = (authenticatedUser, requestedPath) => {
    const role = String(authenticatedUser?.role || "")
      .trim()
      .toUpperCase();

    const isCustomer = role === "CUSTOMER";

    const isValidRequestedPath =
      typeof requestedPath === "string" &&
      requestedPath.startsWith("/") &&
      !requestedPath.startsWith("//") &&
      !["/login", "/signup", "/crm/login", "/staff-recovery", "/forgot-password", "/reset-password"].includes(
        requestedPath
      );

    const isCrmPath =
      isValidRequestedPath &&
      (requestedPath === "/crm" ||
        requestedPath.startsWith("/crm/"));

    // Storefront customers.
    if (isCustomer) {
      return isValidRequestedPath && !isCrmPath
        ? requestedPath
        : "/profile";
    }

    // All non-customer accounts are directed according
    // to their actual assigned CRM page permissions.
    return getPermittedCrmPath(
      authenticatedUser,
      isCrmPath ? requestedPath : ""
    );
  };

  const handleSubmit = async (event) => {
    event.preventDefault();
    if (submitting.current) return;
    submitting.current = true;
    setError("");
    setLoading(true);

    const formData = new FormData(event.currentTarget);

    const email = String(formData.get("email") || "")
      .trim()
      .toLowerCase();

    const password = String(formData.get("password") || "");

    try {
      if (lockedRecovery && !isApiAuthEnabled) throw new Error("Staff recovery requires the backend.");
      let authenticatedUser;

      if (isApiAuthEnabled) {
        // One Django login endpoint for EVERY account.
        authenticatedUser = await loginWithBackend(
          email,
          password,
          null,
          lockedRecovery
        );
      } else {
        // Local demo mode.
        const demoStaff = authenticateDemoCrmUser(
          email,
          password
        );

        if (demoStaff) {
          authenticatedUser = login(demoStaff);
        } else {
          const demoCustomerEmail = "test@test.com";
          const demoCustomerPassword = "123456";

          if (
            email !== demoCustomerEmail ||
            password !== demoCustomerPassword
          ) {
            throw new Error(
              "Invalid email or password. Check your account details."
            );
          }

          authenticatedUser = login({
            id: 1,
            name: "Demo Customer",
            email: demoCustomerEmail,
            role: "CUSTOMER",
            active: true,
          });
        }
      }

      if (authenticatedUser?.mfa_required) {
        setMfa(authenticatedUser);
        event.target.reset();
        return;
      }
      if (!authenticatedUser?.role) {
        throw new Error(
          "The server did not return a valid account role."
        );
      }

      // Role-based automatic navigation.
      const destination = getPostLoginPath(
        authenticatedUser,
        location.state?.from
      );

      navigate(destination, { replace: true });

    } catch (requestError) {
      setError(
        requestError.message ||
          "Could not sign in. Check your email and password."
      );
    } finally {
      submitting.current = false;
      setLoading(false);
    }
  };

  return (
    <AuthLayout>
      <div className={`auth-form-container tg-login-container${mfa ? " tg-login-container--verification" : ""}`}>

        <div className="auth-form-header">
          <span className="auth-small-label">
            {lockedRecovery ? "STAFF SECURITY RECOVERY" : mfa ? "SECURE SIGN-IN" : "WELCOME BACK"}
          </span>

          <h2>{lockedRecovery ? "Recover staff access" : mfa ? "Verify your identity" : "Sign in to TechGear"}</h2>

          <p>
            {lockedRecovery ? "Request restricted recovery. No CRM session is granted." : mfa ? "Complete the security check to continue." : "Access your orders, wishlist and account."}
          </p>
        </div>

        {mfa ? <MfaLoginForm
          key={mfa.challenge}
          challenge={mfa}
          onCancel={() => { setMfa(null); setError(""); }}
          onVerify={async (code, options) => {
            const authenticatedUser = await loginWithBackend("", "", { challenge: mfa.challenge, code, ...options });
            if (authenticatedUser?.mfa_required) { setMfa(authenticatedUser); return; }
            setMfa(null);
            navigate(getPostLoginPath(authenticatedUser, location.state?.from), { replace: true });
          }}
        /> : <form onSubmit={handleSubmit}>
          {lockedRecovery && <div className="tg-security-note" role="note"><ShieldAlert size={18} aria-hidden="true" /><span>For security-locked staff only. Enter your work email and existing password. Independent recovery and unlock approval are required.</span></div>}
          {!lockedRecovery && location.state?.passwordResetComplete && <p role="status">Password updated. Sign in with your new password.</p>}
          {error && (
            <div className="crm-error-banner" role="alert">
              {error}
            </div>
          )}

          <div className="auth-field">
            <label htmlFor="email">
              Email address
            </label>

            <div className="auth-input-wrapper">
              <Mail size={18} />

              <input
                id="email"
                name="email"
                type="email"
                placeholder="Enter your email"
                autoComplete="email"
                required
              />
            </div>
          </div>

          <div className="auth-field">
            <div className="field-label-row">
              <label htmlFor="password">
                Password
              </label>

              {!lockedRecovery && <Link to="/forgot-password" state={location.state}>Forgot password?</Link>}
            </div>

            <div className="auth-input-wrapper">
              <LockKeyhole size={18} />

              <input
                id="password"
                name="password"
                type={showPassword ? "text" : "password"}
                placeholder="Enter your password"
                autoComplete="current-password"
                required
              />

              <button
                type="button"
                className="password-toggle"
                onClick={() =>
                  setShowPassword((current) => !current)
                }
                aria-label={
                  showPassword
                    ? "Hide password"
                    : "Show password"
                }
              >
                {showPassword ? (
                  <EyeOff size={18} />
                ) : (
                  <Eye size={18} />
                )}
              </button>
            </div>
          </div>

          <button
            type="submit"
            className="auth-primary-button"
            disabled={loading}
          >
            {loading ? "Processing…" : lockedRecovery ? "Start restricted recovery" : "Sign In"}
          </button>
          {lockedRecovery && <Link className="tg-login-recovery-link" to="/login" state={location.state}>
            <ArrowLeft size={15} aria-hidden="true" /> Back to normal sign-in
          </Link>}
        </form>}

        {!mfa && !lockedRecovery && <p className="auth-switch">
          Don't have an account?{" "}
          <Link
            to="/signup"
            state={{
              backgroundLocation:
                location.state?.backgroundLocation,
              from: location.state?.from,
            }}
          >
            Signup
          </Link>
        </p>}

      </div>
    </AuthLayout>
  );
}

export default Login;
