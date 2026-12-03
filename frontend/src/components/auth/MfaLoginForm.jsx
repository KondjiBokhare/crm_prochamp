import { useRef, useState } from "react";
import { ArrowLeft, CheckCircle2, ChevronDown, KeyRound, Mail, ShieldCheck } from "lucide-react";
import "./security-auth.css";

function BackToPasswordButton({ onCancel, busy }) {
  return <button type="button" className="tg-mfa-back" onClick={onCancel} disabled={busy}><ArrowLeft size={16} aria-hidden="true" /> Back to password sign-in</button>;
}

export default function MfaLoginForm({ challenge, onVerify, onCancel }) {
  const [code, setCode] = useState("");
  const [newPassword, setNewPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const [error, setError] = useState("");
  const [recovery, setRecovery] = useState(false);
  const [regenerate, setRegenerate] = useState(false);
  const [assisted, setAssisted] = useState(challenge.locked_recovery_only === true);
  const customerEmail = challenge.customer_email_otp === true;
  const registered = !challenge.email_verification_required && !challenge.enrollment_required && !challenge.recovery_email_required && !challenge.recovery_request_submitted && !challenge.replacement_email_required && !challenge.recovery_completed;
  const emailCode = customerEmail || challenge.email_verification_required || challenge.recovery_email_required || challenge.replacement_email_required;
  const showSetup = challenge.enrollment_required || challenge.replacement_totp_required;
  const allowRegenerate = !customerEmail && registered && !challenge.locked_recovery_only && !recovery && !assisted && !showSetup;
  const valid = (assisted || (recovery ? /^[A-F0-9]{24}$/.test(code.replace(/-/g, "")) : /^\d{6}$/.test(code))) && (!challenge.replacement_password_required || (newPassword.length >= 14 && newPassword.length <= 128 && newPassword === confirmPassword));
  const submit = async (event) => {
    event.preventDefault();
    if (inFlight.current || !valid) return;
    inFlight.current = true; setBusy(true); setError("");
    try { await onVerify(code, { recovery, assisted, recovery_email: challenge.recovery_email_required === true, replacement_email: challenge.replacement_email_required === true, replacement_totp: challenge.replacement_totp_required === true, new_password: challenge.replacement_password_required ? newPassword : undefined, regenerate: allowRegenerate && regenerate }); }
    catch (err) { setError(err.message || "Verification failed. Sign in again if your challenge expired."); setCode(""); }
    finally { inFlight.current = false; setBusy(false); }
  };
  const startReplacement = async () => {
    if (inFlight.current) return;
    inFlight.current = true; setBusy(true); setError("");
    try { await onVerify("", { replacement_start: true }); }
    catch (err) { setError(err.message || "Could not start approved recovery."); }
    finally { inFlight.current = false; setBusy(false); }
  };
  if (challenge.recovery_completed) return (
    <section className="tg-mfa-form" role="status">
      <div className="tg-mfa-heading"><span className="tg-mfa-icon"><CheckCircle2 aria-hidden="true" /></span><h3>Authenticator replaced</h3></div>
      <p>{challenge.account_remains_locked ? "Your required credential replacement is complete. Old sessions and backup codes were revoked. Your account remains locked until the administrator requests and an independent Security Officer approves unlock." : "Old sessions and backup codes have been revoked. Sign in with your password and a fresh code from your new authenticator to receive new backup codes."}</p>
      <BackToPasswordButton onCancel={onCancel} busy={busy} />
    </section>
  );
  if (challenge.recovery_request_submitted) return (
    <section className="tg-mfa-form" role="status">
      <div className="tg-mfa-heading"><span className="tg-mfa-icon"><CheckCircle2 aria-hidden="true" /></span><h3>Recovery request submitted</h3></div>
      <p>Your registered email has been verified. Contact your authorized security administrator with this request ID. No CRM session has been created.</p>
      <code className="tg-mfa-key">{challenge.request_id}</code>
      <BackToPasswordButton onCancel={onCancel} busy={busy} />
    </section>
  );
  const title = customerEmail ? "Verify your email to sign in" : challenge.replacement_email_required ? "Verify approved recovery email" : challenge.replacement_totp_required ? "Register your new authenticator" : challenge.recovery_email_required ? "Verify recovery email" : assisted ? "Request account recovery" : challenge.email_verification_required ? "Verify your registered email" : challenge.enrollment_required ? "Set up your authenticator" : recovery ? "Use a recovery code" : "Verify your authenticator";
  const description = customerEmail ? "Enter the six-digit sign-in code sent to your registered email. It expires in five minutes. No authenticator app is needed." : challenge.replacement_email_required ? "Enter the new six-digit code sent to your registered email. This authorizes setup, not CRM access." : challenge.replacement_totp_required ? "Verify a code from the new authenticator. Old credentials are revoked only when this succeeds." : challenge.recovery_email_required ? "Enter the six-digit recovery verification code sent to your registered email. This will submit a request for independent review, not sign you in." : assisted ? "Continue to verify your registered email and request help from your security administrator. No account access will be granted." : challenge.email_verification_required ? "Enter the six-digit setup code sent to your registered email. The code expires after five minutes." : recovery ? "Enter one unused backup code to request recovery. It will be consumed when the recovery email is sent." : "Enter the current six-digit authenticator code. This sign-in challenge expires after five minutes.";
  return (
    <form onSubmit={submit} className="tg-mfa-form" autoComplete="off" aria-busy={busy}>
      <div className="tg-mfa-heading">
        <span className="tg-mfa-icon">{emailCode ? <Mail aria-hidden="true" /> : recovery || assisted ? <KeyRound aria-hidden="true" /> : <ShieldCheck aria-hidden="true" />}</span>
        <div><span className="tg-mfa-kicker">{showSetup ? "AUTHENTICATOR SETUP" : "SECURITY VERIFICATION"}</span><h3>{title}</h3></div>
      </div>
      <p>{description}</p>
      {showSetup && <section className="tg-mfa-setup" aria-label="Authenticator setup instructions">
        <ol><li>Open a trusted authenticator app on your phone.</li><li>Add a time-based account by scanning the QR code.</li><li>Enter the six-digit code generated by your app below.</li></ol>
        {challenge.qr_code && <div className="tg-mfa-qr"><img src={challenge.qr_code} width="200" height="200" alt="Private authenticator setup QR code" /></div>}
        {challenge.setup_key && <details className="tg-mfa-details"><summary>Can't scan? Enter setup key manually <ChevronDown size={15} aria-hidden="true" /></summary><p>Choose Time based in your authenticator and enter this private key.</p><code className="tg-mfa-key">{challenge.setup_key}</code></details>}
        <div className="tg-security-note"><ShieldCheck size={17} aria-hidden="true" /><span>Keep this QR code and setup key private. Never share them in screenshots or messages.</span></div>
      </section>}
      {customerEmail && <div className="tg-security-note"><Mail size={17} aria-hidden="true" /><span>Check your inbox and spam folder. To request another code, return to password sign-in after 60 seconds. Only the latest code works.</span></div>}
      {error && <div className="tg-mfa-error" role="alert">{error}</div>}
      {challenge.replacement_password_required && <div className="tg-mfa-passwords">
        <label htmlFor="replacement-password">New password (14–128 characters)</label>
        <input className="tg-mfa-input" id="replacement-password" type="password" autoComplete="new-password" minLength={14} maxLength={128} value={newPassword} onChange={event => setNewPassword(event.target.value)} required disabled={busy} />
        <label htmlFor="replacement-password-confirm">Confirm new password</label>
        <input className="tg-mfa-input" id="replacement-password-confirm" type="password" autoComplete="new-password" value={confirmPassword} onChange={event => setConfirmPassword(event.target.value)} required disabled={busy} />
        {confirmPassword && newPassword !== confirmPassword && <p className="tg-mfa-error">Passwords do not match.</p>}
      </div>}
      {!assisted && <div className="tg-mfa-field">
        <label htmlFor="mfa-code">{emailCode ? "Email verification code" : recovery ? "Recovery code" : "Authenticator code"}</label>
        <input className={`tg-mfa-input ${recovery ? "tg-mfa-input--recovery" : "tg-mfa-input--otp"}`} id="mfa-code" value={code} onChange={event => setCode(recovery ? event.target.value.toUpperCase().replace(/[^A-F0-9-]/g, "").slice(0, 27) : event.target.value.replace(/[^0-9]/g, "").slice(0, 6))} inputMode={recovery ? "text" : "numeric"} autoComplete={recovery ? "off" : "one-time-code"} maxLength={recovery ? 27 : 6} placeholder={recovery ? "Enter unused recovery code" : "000000"} required autoFocus disabled={busy} spellCheck={false} />
        {!recovery && <span className="tg-mfa-hint">6 digits · Use a fresh code</span>}
      </div>}
      <button className="tg-mfa-primary" type="submit" disabled={busy || !valid}>{busy ? "Verifying…" : customerEmail ? "Verify email and sign in" : challenge.replacement_email_required ? "Verify email and continue" : challenge.replacement_totp_required ? "Replace authenticator" : challenge.recovery_email_required ? "Submit recovery request" : assisted || recovery ? "Send recovery email" : challenge.email_verification_required ? "Verify email and continue" : "Verify and sign in"}</button>
      {!customerEmail && (allowRegenerate || (registered && (challenge.approved_recovery_available || challenge.recovery_available || challenge.assisted_recovery_available))) && <details className="tg-mfa-details tg-mfa-help" open={recovery || assisted ? true : undefined}>
        <summary>Need help or security options? <ChevronDown size={15} aria-hidden="true" /></summary>
        {registered && challenge.approved_recovery_available && <button type="button" className="tg-mfa-secondary" disabled={busy} onClick={startReplacement}>Complete approved account recovery</button>}
        {registered && (challenge.locked_recovery_only || !assisted) && challenge.recovery_available && <button type="button" className="tg-mfa-secondary" disabled={busy} onClick={() => { setRecovery(!recovery); setAssisted(challenge.locked_recovery_only === true && recovery); setCode(""); setError(""); setRegenerate(false); }}>{recovery ? (challenge.locked_recovery_only ? "Request assisted recovery instead" : "Use authenticator instead") : "Use a recovery code instead"}</button>}
        {registered && !challenge.locked_recovery_only && challenge.assisted_recovery_available && <button type="button" className="tg-mfa-secondary" disabled={busy} onClick={() => { setAssisted(!assisted); setRecovery(false); setCode(""); setError(""); setRegenerate(false); }}>{assisted ? "Use authenticator instead" : "I lost my phone and recovery codes"}</button>}
        {allowRegenerate && <label className="tg-mfa-check"><input type="checkbox" checked={regenerate} onChange={event => setRegenerate(event.target.checked)} disabled={busy} /><span>Generate new recovery codes<small>All previous codes will be invalidated after verification.</small></span></label>}
      </details>}
      <BackToPasswordButton onCancel={onCancel} busy={busy} />
    </form>
  );
}
