import { useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { LockKeyhole } from "lucide-react";
import AuthLayout from "../../components/auth/AuthLayout";
import { confirmPasswordReset, isApiAuthEnabled } from "../../services/authApi";

export default function ResetPassword() {
  const location = useLocation();
  const navigate = useNavigate();
  const params = new URLSearchParams(location.hash.slice(1));
  const uid = params.get("uid");
  const token = params.get("token");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const pending = useRef(false);
  const validLink = /^[1-9][0-9]{0,18}$/.test(uid || "") && Boolean(token && token.length <= 128);

  async function submit(event) {
    event.preventDefault();
    if (pending.current || !validLink) return;
    setError("");
    const values = new FormData(event.currentTarget);
    const password = values.get("password");
    if (password !== values.get("confirm_password")) {
      setError("Passwords do not match.");
      return;
    }
    pending.current = true;
    setBusy(true);
    try {
      await confirmPasswordReset(uid, token, password);
      navigate("/login", { replace: true, state: { passwordResetComplete: true } });
    } catch (err) {
      setError(err.message || "Could not reset your password. Request a new link.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return <AuthLayout>
    <div className="auth-form-container">
      <div className="auth-form-header">
        <span className="auth-small-label">ACCOUNT SECURITY</span>
        <h2>Choose a new password</h2>
        <p>Use a strong password between 12 and 128 characters.</p>
      </div>
      {!validLink || !isApiAuthEnabled ? <div className="crm-error-banner" role="alert">This reset link is missing or invalid, or online authentication is unavailable.</div>
        : <form onSubmit={submit}>
          {error && <div className="crm-error-banner" role="alert">{error}</div>}
          {[["password", "New password"], ["confirm_password", "Confirm new password"]].map(([name, label]) =>
            <div className="auth-field" key={name}>
              <label htmlFor={name}>{label}</label>
              <div className="auth-input-wrapper"><LockKeyhole size={18} aria-hidden="true" />
                <input id={name} name={name} type="password" autoComplete="new-password" minLength={12} maxLength={128} required disabled={busy} />
              </div>
            </div>)}
          <button className="auth-primary-button" type="submit" disabled={busy}>{busy ? "Updating…" : "Reset password"}</button>
        </form>}
      <p className="auth-switch"><Link to="/forgot-password" replace>Request a new reset link</Link></p>
      <p className="auth-switch"><Link to="/login" replace>Back to sign in</Link></p>
    </div>
  </AuthLayout>;
}
