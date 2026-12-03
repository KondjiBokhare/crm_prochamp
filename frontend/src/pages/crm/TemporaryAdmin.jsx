import { isApprovalExpired } from "../../services/approvalExpiry";
import { useCurrentTime } from "../../hooks/useCurrentTime";
import { useCallback, useEffect, useState } from "react";
import { useAuth } from "../../context/AuthContext";
import { PageHeader, SectionCard } from "../../components/crm/CrmUI";

export default function TemporaryAdmin() {
  const now = useCurrentTime();
  const { authenticatedRequest } = useAuth();
  const [queue, setQueue] = useState(null);
  const [page, setPage] = useState(1);
  const [selected, setSelected] = useState(null);
  const [note, setNote] = useState("");
  const [otp, setOtp] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const load = useCallback(async () => {
    try {
      setQueue(await authenticatedRequest(`/api/auth/temporary-admin/?page=${page}`));
      setError("");
    } catch (err) {
      setQueue(null); setSelected(null); setOtp(""); setNote(""); setError(err.message);
    }
  }, [authenticatedRequest, page]);
  useEffect(() => {
    load();
    const timer = window.setInterval(load, 15000);
    return () => window.clearInterval(timer);
  }, [load]);
  const expired = !queue || isApprovalExpired(queue.expires_at, now);
  async function lock() {
    if (busy || !queue || isApprovalExpired(queue.expires_at, Date.now()) || !selected || !note.trim() || !/^\d{6}$/.test(otp)) return;
    setBusy(true); setError(""); setNotice("");
    try {
      await authenticatedRequest("/api/auth/temporary-admin/", {method:"POST",body:{target:selected.id,note:note.trim()},actionOtp:otp});
      setSelected(null); setNote(""); await load(); setNotice("Staff account locked. Independent tenant unlock remains required.");
    } catch (err) { setError(err.message); if (err.status === 403) await load(); }
    finally { setOtp(""); setBusy(false); }
  }
  return <>
    <PageHeader eyebrow="EMERGENCY DELEGATION" title="Temporary Administration" description="Limited emergency authority. Your permanent Management role remains unchanged." />
    <SectionCard title="Delegation and staff directory" subtitle="No permission grants, invitations, recovery approvals or unlocks are available." action={<button type="button" onClick={load}>Refresh</button>}>
      {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
      {queue && <p>Grant #{queue.grant} · Incident #{queue.incident} · Expires {new Date(queue.expires_at).toLocaleString()}</p>}
      {expired && <p>Authority unavailable or expired. Sign in again if a new grant has been approved.</p>}
      {!expired && queue.staff.map(person => <div key={person.id} style={{padding:"12px 0",borderBottom:"1px solid #ddd"}}>
        <strong>{person.email}</strong> · {person.role} · {person.security_locked_at ? "Locked" : "Active"}{" "}
        {!person.security_locked_at && <button type="button" disabled={busy} onClick={()=>{setSelected(person);setNote("");setOtp("");}}>Security lock</button>}
      </div>)}
      {!expired && <p><button disabled={page<=1||busy} onClick={()=>{setSelected(null);setPage(p=>p-1);}}>Previous</button>{" "}{queue.page}/{queue.pages}{" "}<button disabled={page>=queue.pages||busy} onClick={()=>{setSelected(null);setPage(p=>p+1);}}>Next</button></p>}
    </SectionCard>
    {!expired && selected && <SectionCard title={`Emergency lock: ${selected.email}`} subtitle="Locks revoke current sessions and survive the end of your delegation. Do not include secrets in the justification.">
      <label htmlFor="temporary-note">Reason</label><br/><textarea id="temporary-note" value={note} maxLength={500} rows={4} onChange={e=>setNote(e.target.value)} disabled={busy}/><br/>
      <label htmlFor="temporary-otp">Fresh authenticator code</label><br/><input id="temporary-otp" type="password" inputMode="numeric" autoComplete="one-time-code" maxLength={6} value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,""))} disabled={busy}/><br/>
      <button type="button" disabled={busy||!note.trim()||otp.length!==6} onClick={lock}>Confirm security lock</button>{" "}
      <button type="button" disabled={busy} onClick={()=>{setSelected(null);setOtp("");setNote("");}}>Cancel</button>
    </SectionCard>}
  </>;
}
