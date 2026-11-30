import { useCallback, useEffect, useState } from "react";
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
    <SectionCard title="Emergency account security" subtitle="Lock compromised staff accounts. Unlock requires a separate administrator request and independent security approval." action={<button type="button" onClick={load} disabled={busy}>Refresh locks</button>}>
      {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
      {reviewer && <>
        <p>Regular staff only. Independent Security Officers and privileged administrators are excluded.</p>
        {queue.staff.map(staff => <div key={staff.id} style={{padding:"10px 0",borderBottom:"1px solid #ddd"}}>
          <strong>{staff.email}</strong> · {staff.role} · {staff.security_locked_at ? "Security locked" : "Not security locked"}{" "}
          {!staff.security_locked_at && <><button type="button" disabled={busy} onClick={()=>choose(staff,"LOCK")}>Emergency lock</button>{" "}<button type="button" disabled={busy} onClick={()=>choose(staff,"LOCK_FOR_RECOVERY")}>Lock and require authenticator reset</button></>}
        </div>)}
      </>}
      {queue && !queue.incidents.length && <EmptyState title="No security incidents" message="No incidents in your security queue."/>}
      {queue?.incidents.map(item => <div key={item.id} style={{padding:"16px 0",borderBottom:"1px solid #ddd"}}>
        <strong>{item.email}</strong> · <StatusBadge status={item.status}/>
        <p>Incident #{item.id} · {new Date(item.locked_at).toLocaleString()}</p>
        <p>Reason: {item.lock_reason}</p><p>Lock alert: {item.alert_sent ? "Sent" : "Not confirmed"}</p>
        {item.status === "UNLOCKED" && <p>Unlock alert: {item.unlock_alert_sent ? "Sent" : "Not confirmed"}</p>}
        {item.request_note && <p>Unlock evidence: {item.request_note}</p>}{item.decision_note && <p>Decision: {item.decision_note}</p>}
        <details><summary>Decision history</summary>{item.history.map((event,index)=><p key={index}>{new Date(event.at).toLocaleString()} · {event.action} · User #{event.actor_id}: {event.note}</p>)}</details>
        {item.requires_authenticator_reset && <p>Authenticator reset: {item.authenticator_reset_at ? "Verified; unlock authorization required" : "Required before unlock"}</p>}
        {reviewer && (!item.requires_authenticator_reset || item.authenticator_reset_at) && ["LOCKED","UNLOCK_REJECTED"].includes(item.status) && <button type="button" disabled={busy} onClick={()=>choose({id:item.user_id,email:item.email},"REQUEST_UNLOCK",item)}>Request unlock</button>}
        {!reviewer && item.status === "PENDING_UNLOCK" && <>
          <button type="button" disabled={busy} onClick={()=>choose({id:item.user_id,email:item.email},"APPROVE_UNLOCK",item)}>Approve unlock</button>{" "}
          <button type="button" disabled={busy} onClick={()=>choose({id:item.user_id,email:item.email},"REJECT_UNLOCK",item)}>Reject unlock</button>
        </>}
      </div>)}
    </SectionCard>
    {selection && <SectionCard title={`${selection.decision.replaceAll("_"," ")} — ${selection.user.email}`} subtitle="Do not include passwords, OTPs or sensitive identity documents in your notes. Unlock only after independently confirming the compromise is resolved.">
      <label htmlFor="security-lock-note">Reason / verification evidence</label><br/>
      <textarea id="security-lock-note" rows={4} maxLength={500} value={note} onChange={e=>setNote(e.target.value)} disabled={busy} style={{width:"100%"}}/>
      <label htmlFor="security-lock-otp">Fresh authenticator code</label><br/>
      <input id="security-lock-otp" type="password" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,""))} disabled={busy}/>
      <p>{selection.decision === "LOCK_FOR_RECOVERY" ? "This revokes sessions and requires a verified authenticator replacement before independent unlock." : selection.decision === "LOCK" ? "This revokes existing sessions and cancels pending recovery requests." : "Unlock does not reset an authenticator or restore old sessions."}</p>
      <button type="button" disabled={busy || !note.trim() || otp.length !== 6} onClick={decide}>Confirm decision</button>{" "}
      <button type="button" disabled={busy} onClick={()=>{setSelection(null);setNote("");setOtp("");}}>Cancel</button>
    </SectionCard>}
  </>;
}
