import { useState } from "react";

export default function MfaLoginForm({ challenge, onVerify, onCancel }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const submit = async (event) => {
    event.preventDefault();
    if (busy || !/^\d{6}$/.test(code)) return;
    setBusy(true);
    setError("");
    try { await onVerify(code); }
    catch (err) { setError(err.message || "Verification failed. Sign in again if your challenge expired."); setCode(""); }
    finally { setBusy(false); }
  };
  return (
    <form onSubmit={submit} className="crm-auth-form" autoComplete="off">
      <h3>{challenge.email_verification_required ? "Verify your registered email" : challenge.enrollment_required ? "Set up your authenticator" : "Verify your authenticator"}</h3>
      {challenge.enrollment_required && <div>
        <p>Scan this QR code using an authenticator app, or enter the setup key manually. Do not share it.</p>
        <img src={challenge.qr_code} width="200" height="200" alt="Authenticator enrollment QR code" style={{ display: "block", margin: "12px auto", maxWidth: "100%" }} />
        <p>Setup key: <code style={{ overflowWrap: "anywhere" }}>{challenge.setup_key}</code></p>
      </div>}
      <p>{challenge.email_verification_required ? "Enter the six-digit setup code sent to your registered email. The code expires after five minutes." : "Enter the current six-digit authenticator code. This sign-in challenge expires after five minutes."}</p>
      {error && <div className="crm-error-banner" role="alert">{error}</div>}
      <div className="auth-field">
        <label htmlFor="mfa-code">{challenge.email_verification_required ? "Email verification code" : "Authenticator code"}</label>
        <div className="auth-input-wrapper">
          <input id="mfa-code" value={code} onChange={event => setCode(event.target.value.replace(/[^0-9]/g, "").slice(0, 6))} inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required autoFocus disabled={busy} />
        </div>
      </div>
      <button className="auth-primary-button" type="submit" disabled={busy || code.length !== 6}>{busy ? "Verifying…" : challenge.email_verification_required ? "Verify email and continue" : "Verify and sign in"}</button>
      <button type="button" className="crm-button" onClick={onCancel} disabled={busy}>Back to password sign-in</button>
    </form>
  );
}
