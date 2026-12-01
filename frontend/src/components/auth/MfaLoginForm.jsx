import { useState } from "react";

export default function MfaLoginForm({ challenge, onVerify, onCancel }) {
  const [code, setCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [regenerate, setRegenerate] = useState(false);
  const [assisted, setAssisted] = useState(challenge.locked_recovery_only === true);
  const customerEmail = challenge.customer_email_otp === true;
  const registered = !challenge.email_verification_required && !challenge.enrollment_required && !challenge.recovery_email_required && !challenge.recovery_request_submitted && !challenge.replacement_email_required && !challenge.recovery_completed;
  const valid = (assisted || (recovery ? /^[A-F0-9]{24}$/.test(code.replace(/-/g, "")) : /^\d{6}$/.test(code))) && (!challenge.replacement_password_required || (newPassword.length >= 14 && newPassword.length <= 128 && newPassword === confirmPassword));
  const submit = async (event) => {
    event.preventDefault();
    if (busy || !valid) return;
    setBusy(true);
    setError("");
    try { await onVerify(code, { recovery, assisted, recovery_email: challenge.recovery_email_required === true, replacement_email: challenge.replacement_email_required === true, replacement_totp: challenge.replacement_totp_required === true, new_password: challenge.replacement_password_required ? newPassword : undefined, regenerate: registered && !recovery && !assisted && regenerate }); }
    catch (err) { setError(err.message || "Verification failed. Sign in again if your challenge expired."); setCode(""); }
    finally { setBusy(false); }
  };
  const startReplacement = async () => {
    if (busy) return;
    setBusy(true); setError("");
    try { await onVerify("", { replacement_start: true }); }
    catch (err) { setError(err.message || "Could not start approved recovery."); }
    finally { setBusy(false); }
  };
  if (challenge.recovery_completed) return (
    <section className="crm-auth-form" role="status">
      <h3>Authenticator replaced</h3>
      <p>{challenge.account_remains_locked ? "Your required credential replacement is complete. Old sessions and backup codes were revoked. Your account remains locked until the administrator requests and an independent Security Officer approves unlock." : "Old sessions and backup codes have been revoked. Sign in with your password and a fresh code from your new authenticator to receive new backup codes."}</p>
      <button type="button" className="crm-button" onClick={onCancel}>Back to sign-in</button>
    </section>
  );
  if (challenge.recovery_request_submitted) return (
    <section className="crm-auth-form" role="status">
      <h3>Recovery request submitted</h3>
      <p>Your registered email has been verified. Contact your authorized security administrator with this request ID. No CRM session has been created.</p>
      <p><code style={{overflowWrap: "anywhere"}}>{challenge.request_id}</code></p>
      <button type="button" className="crm-button" onClick={onCancel}>Back to sign-in</button>
    </section>
  );
  return (
    <form onSubmit={submit} className="crm-auth-form" autoComplete="off">
      <h3>{customerEmail ? "Verify your email to sign in" : challenge.replacement_email_required ? "Verify approved recovery email" : challenge.replacement_totp_required ? "Register your new authenticator" : challenge.recovery_email_required ? "Verify recovery email" : assisted ? "Request account recovery" : challenge.email_verification_required ? "Verify your registered email" : challenge.enrollment_required ? "Set up your authenticator" : recovery ? "Use a recovery code" : "Verify your authenticator"}</h3>
      {challenge.enrollment_required && <div>
        <p>Scan this QR code using an authenticator app, or enter the setup key manually. Do not share it.</p>
        <img src={challenge.qr_code} width="200" height="200" alt="Authenticator enrollment QR code" style={{ display: "block", margin: "12px auto", maxWidth: "100%" }} />
        <p>Setup key: <code style={{ overflowWrap: "anywhere" }}>{challenge.setup_key}</code></p>
      </div>}
      <p>{customerEmail ? "Enter the six-digit sign-in code sent to your registered email. It expires in five minutes. No authenticator app is needed." : challenge.replacement_email_required ? "Enter the new six-digit code sent to your registered email. This authorizes setup, not CRM access." : challenge.replacement_totp_required ? "Scan the new QR code and verify a code from the new authenticator. Old credentials are revoked only when this succeeds." : challenge.recovery_email_required ? "Enter the six-digit recovery verification code sent to your registered email. This will submit a request for independent review, not sign you in." : assisted ? "Continue to verify your registered email and request help from your security administrator. No account access will be granted." : challenge.email_verification_required ? "Enter the six-digit setup code sent to your registered email. The code expires after five minutes." : recovery ? "Enter one unused backup code to request recovery. It will be consumed when the recovery email is sent." : "Enter the current six-digit authenticator code. This sign-in challenge expires after five minutes."}</p>
      {customerEmail && <p>Check your inbox and spam folder. To request another code, return to password sign-in after 60 seconds. Only the latest code works; do not share it.</p>}
      {error && <div className="crm-error-banner" role="alert">{error}</div>}
      {challenge.replacement_password_required && <div className="auth-field">
        <label htmlFor="replacement-password">New password (14–128 characters)</label>
        <input id="replacement-password" type="password" autoComplete="new-password" minLength={14} maxLength={128} value={newPassword} onChange={event => setNewPassword(event.target.value)} required disabled={busy} />
        <label htmlFor="replacement-password-confirm">Confirm new password</label>
        <input id="replacement-password-confirm" type="password" autoComplete="new-password" value={confirmPassword} onChange={event => setConfirmPassword(event.target.value)} required disabled={busy} />
      </div>}
      {!assisted && <div className="auth-field">
        <label htmlFor="mfa-code">{(customerEmail || challenge.email_verification_required || challenge.recovery_email_required || challenge.replacement_email_required) ? "Email verification code" : recovery ? "Recovery code" : "Authenticator code"}</label>
        <div className="auth-input-wrapper">
          <input id="mfa-code" value={code} onChange={event => setCode(recovery ? event.target.value.toUpperCase().replace(/[^A-F0-9-]/g, "").slice(0, 27) : event.target.value.replace(/[^0-9]/g, "").slice(0, 6))} inputMode={recovery ? "text" : "numeric"} autoComplete={recovery ? "off" : "one-time-code"} maxLength={recovery ? 27 : 6} required autoFocus disabled={busy} spellCheck={false} />
        </div>
      </div>}
      {!customerEmail && registered && !challenge.locked_recovery_only && !recovery && !assisted && <label><input type="checkbox" checked={regenerate} onChange={event => setRegenerate(event.target.checked)} disabled={busy} /> Generate new recovery codes (replaces all previous codes)</label>}
      <button className="auth-primary-button" type="submit" disabled={busy || !valid}>{busy ? "Verifying…" : customerEmail ? "Verify email and sign in" : challenge.replacement_email_required ? "Verify email and continue" : challenge.replacement_totp_required ? "Replace authenticator" : challenge.recovery_email_required ? "Submit recovery request" : assisted || recovery ? "Send recovery email" : challenge.email_verification_required ? "Verify email and continue" : "Verify and sign in"}</button>
      {registered && challenge.approved_recovery_available && <button type="button" className="crm-button" disabled={busy} onClick={startReplacement}>Complete approved account recovery</button>}
      {registered && (challenge.locked_recovery_only || !assisted) && challenge.recovery_available && <button type="button" className="crm-button" disabled={busy} onClick={() => { setRecovery(!recovery); setAssisted(challenge.locked_recovery_only === true && recovery); setCode(""); setError(""); setRegenerate(false); }}>{recovery ? (challenge.locked_recovery_only ? "Request assisted recovery instead" : "Use authenticator instead") : "Use a recovery code instead"}</button>}
      {registered && !challenge.locked_recovery_only && challenge.assisted_recovery_available && <button type="button" className="crm-button" disabled={busy} onClick={() => { setAssisted(!assisted); setRecovery(false); setCode(""); setError(""); setRegenerate(false); }}>{assisted ? "Use authenticator instead" : "I lost my phone and recovery codes"}</button>}
      <button type="button" className="crm-button" onClick={onCancel} disabled={busy}>Back to password sign-in</button>
    </form>
  );
}
