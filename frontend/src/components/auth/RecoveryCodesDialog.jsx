import { useEffect, useRef, useState } from "react";
import "./security-auth.css";

export default function RecoveryCodesDialog({ notice, onClose }) {
  const dialog = useRef(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
    return () => { if (element?.open) element.close(); };
  }, []);
  return <dialog ref={dialog} aria-labelledby="recovery-codes-title" onCancel={event => event.preventDefault()} className="tg-recovery-dialog">
    <h2 id="recovery-codes-title">{notice.codes ? "Save your recovery codes" : "Recovery code used"}</h2>
    {notice.codes ? <>
      <p>Each code works once with your password. Save these privately offline or in a password manager. They will not be shown again. Do not share them.</p>
      <ul>
        {notice.codes.map(code => <li key={code}>{code}</li>)}
      </ul>
      <label className="tg-mfa-check"><input type="checkbox" checked={saved} onChange={event => setSaved(event.target.checked)} /><span>I have saved my codes securely.</span></label>
    </> : <p>{notice.remaining} unused recovery codes remain. A recovery code does not reset your authenticator. If you still have access to your authenticator, you can generate a replacement batch at your next TOTP sign-in. Contact your authorized security administrator if your device is lost.</p>}
    <div><button type="button" className="tg-mfa-primary" onClick={onClose} disabled={Boolean(notice.codes) && !saved}>Continue</button></div>
  </dialog>;
}
