import { useState } from "react";

export default function MfaLoginForm({ challenge, onVerify, onCancel }) {
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [regenerate, setRegenerate] = useState(false);
  const registered = !challenge.email_verification_required && !challenge.enrollment_required;
  const valid = recovery ? /^[A-F0-9]{24}$/.test(code.replace(/-/g, "")) : /^\d{6}$/.test(code);
  const submit = async (event) => {
    event.preventDefault();
    if (busy || !valid) return;
    setBusy(true);
    setError("");
    try { await onVerify(code, { recovery, regenerate: registered && !recovery && regenerate }); }
    catch (err) { setError(err.message || "Verification failed. Sign in again if your challenge expired."); setCode(""); }
    finally { setBusy(false); }
  };
  return (
    <form onSubmit={submit} className="crm-auth-form" autoComplete="off">
      <h3>{challenge.email_verification_required ? "Verify your registered email" : challenge.enrollment_required ? "Set up your authenticator" : recovery ? "Use a recovery code" : "Verify your authenticator"}</h3>
      {challenge.enrollment_required && <div>
        <p>Scan this QR code using an authenticator app, or enter the setup key manually. Do not share it.</p>
        <img src={challenge.qr_code} width="200" height="200" alt="Authenticator enrollment QR code" style={{ display: "block", margin: "12px auto", maxWidth: "100%" }} />
        <p>Setup key: <code style={{ overflowWrap: "anywhere" }}>{challenge.setup_key}</code></p>
      </div>}
      <p>{challenge.email_verification_required ? "Enter the six-digit setup code sent to your registered email. The code expires after five minutes." : recovery ? "Enter one unused backup code. Each code can be used once." : "Enter the current six-digit authenticator code. This sign-in challenge expires after five minutes."}</p>
      {error && <div className="crm-error-banner" role="alert">{error}</div>}
      <div className="auth-field">
        <label htmlFor="mfa-code">{challenge.email_verification_required ? "Email verification code" : recovery ? "Recovery code" : "Authenticator code"}</label>
        <div className="auth-input-wrapper">
          <input id="mfa-code" value={code} onChange={event => setCode(recovery ? event.target.value.toUpperCase().replace(/[^A-F0-9-]/g, "").slice(0, 27) : event.target.value.replace(/[^0-9]/g, "").slice(0, 6))} inputMode={recovery ? "text" : "numeric"} autoComplete={recovery ? "off" : "one-time-code"} maxLength={recovery ? 27 : 6} required autoFocus disabled={busy} spellCheck={false} />
        </div>
      </div>
      {registered && !recovery && <label><input type="checkbox" checked={regenerate} onChange={event => setRegenerate(event.target.checked)} disabled={busy} /> Generate new recovery codes (replaces all previous codes)</label>}
      <button className="auth-primary-button" type="submit" disabled={busy || !valid}>{busy ? "Verifying…" : challenge.email_verification_required ? "Verify email and continue" : "Verify and sign in"}</button>
      {registered && challenge.recovery_available && <button type="button" className="crm-button" disabled={busy} onClick={() => { setRecovery(!recovery); setCode(""); setError(""); setRegenerate(false); }}>{recovery ? "Use authenticator instead" : "Use a recovery code instead"}</button>}
      <button type="button" className="crm-button" onClick={onCancel} disabled={busy}>Back to password sign-in</button>
    </form>
  );
}
