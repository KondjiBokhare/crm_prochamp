import { useCallback, useEffect, useState } from "react";
import { RefreshCw, ShieldAlert, ShieldCheck, LockKeyhole, History } from "lucide-react";
import { SectionCard, EmptyState, StatusBadge } from "./CrmUI";

export default function AccountSecurityLocks({ authenticatedRequest }) {
  const [queue, setQueue] = useState(null);
  const [selection, setSelection] = useState(null);
  const [note, setNote] = useState("");
  const [otp, setOtp] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const load = useCallback(async () => {
    try { setQueue(await authenticatedRequest("/api/auth/security-locks/")); setError(""); }
    catch (err) { setError(err.message); setQueue(null); }
  }, [authenticatedRequest]);
  useEffect(() => { load(); }, [load]);
  const reviewer = queue?.authority === "REVIEWER";
  function choose(user, decision, incident = null) {
    setSelection({ user, decision, incident }); setNote(""); setOtp(""); setError(""); setNotice("");
  }
  async function decide() {
    if (!selection || busy || !note.trim() || !/^\d{6}$/.test(otp)) return;
    setBusy(true); setNotice(""); setError("");
    try {
      await authenticatedRequest(`/api/auth/security-locks/${selection.user.id}/decision/`, {
        method: "POST", actionOtp: otp,
        body: { decision: selection.decision, note: note.trim(), incident_id: selection.incident?.id, revision: selection.incident?.revision },
      });
      setSelection(null); setNote(""); await load(); setNotice("Security decision recorded.");
    } catch (err) { setError(err.message); }
    finally { setOtp(""); setBusy(false); }
  }
  return <>
    <SectionCard className="recovery-card" title="Emergency account security" subtitle="Lock compromised staff accounts. Unlock requires a separate administrator request and independent security approval." action={<button className="recovery-button recovery-secondary" type="button" onClick={load} disabled={busy}><RefreshCw size={15} aria-hidden="true" /> Refresh locks</button>}>
      <div className="recovery-card-body">
        {error && <p className="recovery-feedback recovery-error" role="alert">{error}</p>}{notice && <p className="recovery-feedback recovery-success" role="status">{notice}</p>}
        {!queue && !error && <p className="crm-loading" role="status">Loading account security…</p>}
        {reviewer && <>
          <h3 className="recovery-subheading">Eligible staff accounts</h3>
          <p className="recovery-guidance"><ShieldAlert size={18} aria-hidden="true" /><span>Regular staff only. Independent Security Officers and privileged administrators are excluded.</span></p>
          <div className="recovery-list recovery-staff-list">
            {queue.staff.map(staff => <article key={staff.id} className="recovery-record">
              <div className="recovery-record-heading"><div className="recovery-record-identity"><span className="recovery-record-icon"><LockKeyhole size={18} aria-hidden="true" /></span><div><strong>{staff.email}</strong><p>{staff.role}</p></div></div><StatusBadge status={staff.security_locked_at ? "Security locked" : "Not security locked"} /></div>
              {!staff.security_locked_at && <div className="recovery-actions"><button className="recovery-button recovery-danger" type="button" disabled={busy} onClick={()=>choose(staff,"LOCK")}>Emergency lock</button><button className="recovery-button recovery-danger" type="button" disabled={busy} onClick={()=>choose(staff,"LOCK_FOR_RECOVERY")}>Lock and require authenticator reset</button></div>}
            </article>)}
            {!queue.staff.length && <p className="crm-loading">No eligible staff accounts.</p>}
          </div>
        </>}
        <h3 className="recovery-subheading">Security incidents</h3>
        {queue && !queue.incidents.length && <EmptyState title="No security incidents" message="No incidents in your security queue."/>}
        <div className="recovery-list">
          {queue?.incidents.map(item => <article key={item.id} className={`recovery-record${selection?.incident?.id === item.id ? " recovery-record-selected" : ""}`}>
            <div className="recovery-record-heading"><div className="recovery-record-identity"><span className="recovery-record-icon"><ShieldAlert size={18} aria-hidden="true" /></span><div><strong>{item.email}</strong><p>Incident #{item.id}</p></div></div><StatusBadge status={item.status}/></div>
            <dl className="recovery-facts"><div><dt>Locked at</dt><dd>{new Date(item.locked_at).toLocaleString()}</dd></div><div><dt>Lock alert</dt><dd>{item.alert_sent ? "Sent" : "Not confirmed"}</dd></div>{item.status === "UNLOCKED" && <div><dt>Unlock alert</dt><dd>{item.unlock_alert_sent ? "Sent" : "Not confirmed"}</dd></div>}</dl>
            <p className="recovery-note"><strong>Reason:</strong> {item.lock_reason}</p>
            {item.request_note && <p className="recovery-note"><strong>Unlock evidence:</strong> {item.request_note}</p>}{item.decision_note && <p className="recovery-note"><strong>Decision:</strong> {item.decision_note}</p>}
            {item.requires_authenticator_reset && <p className="recovery-guidance"><ShieldCheck size={18} aria-hidden="true" /><span>Authenticator reset: {item.authenticator_reset_at ? "Verified; unlock authorization required" : "Required before unlock"}</span></p>}
            <details className="recovery-history"><summary><History size={15} aria-hidden="true" /> Decision history</summary><div>{item.history.map((event,index)=><p key={index}>{new Date(event.at).toLocaleString()} · {event.action} · User #{event.actor_id}: {event.note}</p>)}</div></details>
            <div className="recovery-actions">
              {reviewer && (!item.requires_authenticator_reset || item.authenticator_reset_at) && ["LOCKED","UNLOCK_REJECTED"].includes(item.status) && <button className="recovery-button recovery-primary" type="button" disabled={busy} onClick={()=>choose({id:item.user_id,email:item.email},"REQUEST_UNLOCK",item)}>Request unlock</button>}
              {!reviewer && item.status === "PENDING_UNLOCK" && <>
                <button className="recovery-button recovery-danger" type="button" disabled={busy} onClick={()=>choose({id:item.user_id,email:item.email},"REJECT_UNLOCK",item)}>Reject unlock</button>
                <button className="recovery-button recovery-primary" type="button" disabled={busy} onClick={()=>choose({id:item.user_id,email:item.email},"APPROVE_UNLOCK",item)}>Approve unlock</button>
              </>}
            </div>
          </article>)}
        </div>
      </div>
    </SectionCard>
    {selection && <SectionCard className="recovery-card recovery-decision" title={`${selection.decision.replaceAll("_"," ")} — ${selection.user.email}`} subtitle="Do not include passwords, OTPs or sensitive identity documents in your notes. Unlock only after independently confirming the compromise is resolved.">
      <div className="recovery-card-body recovery-form">
        <div className="recovery-field"><label htmlFor="security-lock-note">Reason / verification evidence <span aria-hidden="true">*</span></label>
          <textarea id="security-lock-note" rows={4} maxLength={500} value={note} onChange={e=>setNote(e.target.value)} disabled={busy} placeholder="Record the reason or independently verified evidence." />
          <small className="recovery-character-count">{note.length}/500</small></div>
        <div className="recovery-field"><label htmlFor="security-lock-otp">Fresh authenticator code <span aria-hidden="true">*</span></label>
          <input className="recovery-otp" id="security-lock-otp" type="password" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,""))} disabled={busy} placeholder="••••••" /></div>
        <p className="recovery-guidance"><ShieldAlert size={18} aria-hidden="true" /><span>{selection.decision === "LOCK_FOR_RECOVERY" ? "This revokes sessions and requires a verified authenticator replacement before independent unlock." : selection.decision === "LOCK" ? "This revokes existing sessions and cancels pending recovery requests." : "Unlock does not reset an authenticator or restore old sessions."}</span></p>
        <div className="recovery-actions">
          <button className="recovery-button recovery-secondary" type="button" disabled={busy} onClick={()=>{setSelection(null);setNote("");setOtp("");}}>Cancel</button>
          <button className={`recovery-button ${["LOCK","LOCK_FOR_RECOVERY","REJECT_UNLOCK"].includes(selection.decision) ? "recovery-danger" : "recovery-primary"}`} type="button" disabled={busy || !note.trim() || otp.length !== 6} onClick={decide}>{busy ? "Processing…" : "Confirm decision"}</button>
        </div>
      </div>
    </SectionCard>}
  </>;
}
