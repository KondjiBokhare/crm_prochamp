import { useCallback, useEffect, useState } from "react";
import { Navigate } from "react-router-dom";
import { RefreshCw, ShieldCheck, ShieldAlert, ClipboardCheck, KeyRound } from "lucide-react";
import "../../styles/account-recovery.css";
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
  return <div className="crm-recovery-workspace">
    <PageHeader eyebrow="ACCOUNT SECURITY" title="Account Recovery" description={queue?.authority === "APPROVER" ? "Independent final security decisions" : "Verify employee identity through trusted company records before forwarding a request."} />
    <div className="recovery-overview">
      <div className="recovery-overview-icon"><ShieldCheck size={25} aria-hidden="true" /></div>
      <div className="recovery-overview-copy">
        <span className="recovery-kicker">INDEPENDENT RECOVERY WORKFLOW</span>
        <h2>{queue?.authority === "APPROVER" ? "Final security approval" : queue?.authority === "REVIEWER" ? "Identity verification" : "Recovery workspace"}</h2>
        <p>Review evidence, record a decision and verify a fresh authenticator code. Recovery authorization does not itself unlock an account.</p>
      </div>
      {queue && <div className="recovery-overview-count"><strong>{queue.requests.filter(item => item.status === expected).length}</strong><span>Awaiting your decision</span></div>}
    </div>
    <SectionCard className="recovery-card" title="Recovery requests" subtitle="No account reset or access token is issued by this screen." action={<button className="recovery-button recovery-secondary" type="button" onClick={load} disabled={busy}><RefreshCw size={15} aria-hidden="true" /> Refresh</button>}>
      <div className="recovery-card-body">
        {error && <p className="recovery-feedback recovery-error" role="alert">{error}</p>}{notice && <p className="recovery-feedback recovery-success" role="status">{notice}</p>}
        {!queue && !error && <p className="crm-loading" role="status">Loading recovery requests…</p>}
        {queue && !queue.requests.length && <EmptyState title="No requests" message="Your recovery queue is empty." />}
        <div className="recovery-list">
          {queue?.requests.map(item => <article key={item.id} className={`recovery-record${selected?.id === item.id ? " recovery-record-selected" : ""}`}>
            <div className="recovery-record-heading">
              <div className="recovery-record-identity"><span className="recovery-record-icon"><KeyRound size={18} aria-hidden="true" /></span><div><strong>{item.email}</strong><p>{item.role} · Request #{item.id}</p></div></div>
              <StatusBadge status={item.status} />
            </div>
            <dl className="recovery-facts">
              <div><dt>Recovery method</dt><dd>{item.method}</dd></div>
              <div><dt>Mailbox verified</dt><dd>{new Date(item.verified_at).toLocaleString()}</dd></div>
              <div><dt>Expires</dt><dd>{new Date(item.expires_at).toLocaleString()}</dd></div>
            </dl>
            {item.security_incident_id && <p className="recovery-guidance"><ShieldAlert size={17} aria-hidden="true" /><span>Security lock incident #{item.security_incident_id} — authenticator replacement before separate unlock</span></p>}
            {item.review_note && <p className="recovery-note"><strong>Review:</strong> {item.review_note}</p>}{item.decision_note && <p className="recovery-note"><strong>Decision:</strong> {item.decision_note}</p>}
            {item.status === expected && <div className="recovery-actions"><button className="recovery-button recovery-primary" type="button" disabled={busy} onClick={() => {setSelected(item); setNote(""); setOtp("");}}><ClipboardCheck size={16} aria-hidden="true" /> Open request</button></div>}
          </article>)}
        </div>
      </div>
    </SectionCard>
    {selected && <SectionCard className="recovery-card recovery-decision" title={`Decision for ${selected.email}`} subtitle="Confirm independent identity evidence. Do not enter passwords, OTPs or identity-document numbers in notes.">
      <div className="recovery-card-body recovery-form">
        <div className="recovery-field"><label htmlFor="recovery-note">Verification evidence or rejection reason <span aria-hidden="true">*</span></label>
          <textarea id="recovery-note" maxLength={500} value={note} onChange={e=>setNote(e.target.value)} disabled={busy} rows={4} placeholder="Describe the verified evidence or reason for rejection." />
          <small className="recovery-character-count">{note.length}/500</small></div>
        <div className="recovery-field"><label htmlFor="recovery-otp">Fresh authenticator code <span aria-hidden="true">*</span></label>
          <input className="recovery-otp" id="recovery-otp" type="password" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,""))} disabled={busy} placeholder="••••••" /></div>
        <p className="recovery-guidance"><ShieldCheck size={18} aria-hidden="true" /><span>Use a new code; previously consumed codes cannot be reused.</span></p>
        <div className="recovery-actions">
          <button className="recovery-button recovery-secondary" type="button" disabled={busy} onClick={()=>{setSelected(null);setOtp("");setNote("");}}>Cancel</button>
          <button className="recovery-button recovery-danger" type="button" disabled={busy || !note.trim() || otp.length !== 6} onClick={()=>decide("REJECT")}>Reject</button>
          <button className="recovery-button recovery-primary" type="button" disabled={busy || !note.trim() || otp.length !== 6} onClick={()=>decide(action)}>{busy ? "Processing…" : action === "VERIFY" ? "Verify and forward" : "Final approve"}</button>
        </div>
      </div>
    </SectionCard>}
    <AccountSecurityLocks authenticatedRequest={authenticatedRequest} />
  </div>;
}
