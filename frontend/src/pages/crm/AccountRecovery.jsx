import { useCallback, useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import AccountSecurityLocks from "../../components/crm/AccountSecurityLocks";
import { useAuth } from "../../context/AuthContext";
import { PageHeader, SectionCard, EmptyState, StatusBadge } from "../../components/crm/CrmUI";

export default function AccountRecovery() {
  const { user, authenticatedRequest } = useAuth();
  const [queue, setQueue] = useState(null);
  const [selected, setSelected] = useState(null);
  const [note, setNote] = useState("");
  const [otp, setOtp] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const load = useCallback(async () => {
    if (!user?.recoveryAuthority) return;
    try { setQueue(await authenticatedRequest("/api/auth/recovery-requests/")); setError(""); }
    catch (err) { setQueue(null); setError(err.message); }
  }, [authenticatedRequest, user?.recoveryAuthority]);
  useEffect(() => { load(); }, [load]);
  if (!user?.recoveryAuthority) return <Navigate to="/unauthorized" replace />;
  const expected = queue?.authority === "REVIEWER" ? "PENDING_REVIEW" : "PENDING_APPROVAL";
  const action = queue?.authority === "REVIEWER" ? "VERIFY" : "APPROVE";
  async function decide(decision) {
    if (!selected || busy || !note.trim() || !/^\d{6}$/.test(otp)) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await authenticatedRequest(`/api/auth/recovery-requests/${selected.id}/decision/`, {
        method: "POST", body: { decision, note: note.trim() }, actionOtp: otp,
      });
      setSelected(null); setNote(""); await load(); setNotice("Decision recorded. No authenticator reset has been performed.");
    } catch (err) { setError(err.message); }
    finally { setOtp(""); setBusy(false); }
  }
  return <>
    <PageHeader eyebrow="ACCOUNT SECURITY" title="Account Recovery" description={queue?.authority === "APPROVER" ? "Independent final security decisions" : "Verify employee identity through trusted company records before forwarding a request."} />
    <SectionCard title="Recovery requests" subtitle="No account reset or access token is issued by this screen." action={<button type="button" onClick={load} disabled={busy}>Refresh</button>}>
      {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
      {queue && !queue.requests.length && <EmptyState title="No requests" message="Your recovery queue is empty." />}
      {queue?.requests.map(item => <div key={item.id} style={{padding: "16px 0", borderBottom: "1px solid #ddd"}}>
        <strong>{item.email}</strong> · {item.role} <StatusBadge status={item.status} />
        <p>Reference: {item.id} · {item.method}</p>
        {item.security_incident_id && <p>Security lock incident #{item.security_incident_id} — authenticator replacement before separate unlock</p>}
        <p>Mailbox verified: {new Date(item.verified_at).toLocaleString()} · Expires: {new Date(item.expires_at).toLocaleString()}</p>
        {item.review_note && <p>Review: {item.review_note}</p>}{item.decision_note && <p>Decision: {item.decision_note}</p>}
        {item.status === expected && <button type="button" disabled={busy} onClick={() => {setSelected(item); setNote(""); setOtp("");}}>Open request</button>}
      </div>)}
    </SectionCard>
    {selected && <SectionCard title={`Decision for ${selected.email}`} subtitle="Confirm independent identity evidence. Do not enter passwords, OTPs or identity-document numbers in notes.">
      <label htmlFor="recovery-note">Verification evidence or rejection reason</label><br />
      <textarea id="recovery-note" maxLength={500} value={note} onChange={e=>setNote(e.target.value)} disabled={busy} rows={4} style={{width:"100%"}} />
      <label htmlFor="recovery-otp">Fresh authenticator code</label><br />
      <input id="recovery-otp" type="password" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,""))} disabled={busy}/>
      <p>Use a new code; previously consumed codes cannot be reused.</p>
      <button type="button" disabled={busy || !note.trim() || otp.length !== 6} onClick={()=>decide(action)}>{action === "VERIFY" ? "Verify and forward" : "Final approve"}</button>{" "}
      <button type="button" disabled={busy || !note.trim() || otp.length !== 6} onClick={()=>decide("REJECT")}>Reject</button>{" "}
      <button type="button" disabled={busy} onClick={()=>{setSelected(null);setOtp("");setNote("");}}>Cancel</button>
    </SectionCard>}
    <AccountSecurityLocks authenticatedRequest={authenticatedRequest} />
  </>;
}
