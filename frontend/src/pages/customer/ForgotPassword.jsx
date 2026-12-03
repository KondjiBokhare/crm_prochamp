import { useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { Mail } from "lucide-react";
import AuthLayout from "../../components/auth/AuthLayout";
import { isApiAuthEnabled, requestPasswordReset } from "../../services/authApi";

export default function ForgotPassword() {
  const location = useLocation();
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const pending = useRef(false);

  async function submit(event) {
    event.preventDefault();
    if (pending.current) return;
    pending.current = true;
    setBusy(true);
    setError("");
    const email = new FormData(event.currentTarget).get("email");
    try {
      const result = await requestPasswordReset(email);
      setMessage(result.detail);
    } catch (err) {
      setError(err.message || "Could not request a reset. Try again later.");
    } finally {
      pending.current = false;
      setBusy(false);
    }
  }

  return <AuthLayout>
    <div className="auth-form-container tg-login-container">
      <div className="auth-form-header">
        <span className="auth-small-label">ACCOUNT SECURITY</span>
        <h2>Forgot your password?</h2>
        <p>Enter your customer account email to receive a secure reset link.</p>
      </div>
      {!isApiAuthEnabled ? <p role="status">Password reset is available in online mode only.</p>
        : message ? <p role="status">{message}</p>
        : <form onSubmit={submit}>
          {error && <div className="crm-error-banner" role="alert">{error}</div>}
          <div className="auth-field">
            <label htmlFor="reset-email">Email address</label>
            <div className="auth-input-wrapper"><Mail size={18} aria-hidden="true" />
              <input id="reset-email" name="email" type="email" autoComplete="email" maxLength={254} required disabled={busy} />
            </div>
          </div>
          <button className="auth-primary-button" type="submit" disabled={busy}>{busy ? "Sending…" : "Send reset link"}</button>
        </form>}
      {message && <p className="auth-switch"><button className="tg-login-recovery-link" type="button" onClick={() => setMessage("")}>Request another link</button></p>}
      <p className="auth-switch"><Link to="/login" state={location.state}>Back to sign in</Link></p>
      <p className="auth-switch">Staff: contact your organization administrator for account recovery.</p>
    </div>
  </AuthLayout>;
}
