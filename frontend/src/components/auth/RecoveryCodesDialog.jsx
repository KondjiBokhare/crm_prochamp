import { useEffect, useRef, useState } from "react";

export default function RecoveryCodesDialog({ notice, onClose }) {
  const dialog = useRef(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    return () => { if (element?.open) element.close(); };
  }, []);
  return <dialog ref={dialog} aria-labelledby="recovery-codes-title" onCancel={event => event.preventDefault()} style={{ maxWidth: "min(92vw, 520px)", maxHeight: "85vh", overflow: "auto", margin: "auto", padding: 24, borderRadius: 12, background: "#fff", color: "#172033" }}>
    <h2 id="recovery-codes-title">{notice.codes ? "Save your recovery codes" : "Recovery code used"}</h2>
    {notice.codes ? <>
      <p>Each code works once with your password. Save these privately offline or in a password manager. They will not be shown again. Do not share them.</p>
      <ul style={{ listStyle: "none", padding: 0, fontFamily: "monospace", lineHeight: 1.8, overflowWrap: "anywhere" }}>
        {notice.codes.map(code => <li key={code}>{code}</li>)}
      </ul>
      <label><input type="checkbox" checked={saved} onChange={event => setSaved(event.target.checked)} /> I have saved my codes securely.</label>
    </> : <p>{notice.remaining} unused recovery codes remain. A recovery code does not reset your authenticator. If you still have access to your authenticator, you can generate a replacement batch at your next TOTP sign-in. Contact your authorized security administrator if your device is lost.</p>}
    <div style={{ marginTop: 16 }}><button type="button" className="auth-primary-button" onClick={onClose} disabled={Boolean(notice.codes) && !saved}>Continue</button></div>
  </dialog>;
}
