import { useEffect, useRef, useState } from "react";
import { ClipboardCheck, FilePlus2, RefreshCw, ShieldCheck } from "lucide-react";
import "../../styles/category-approval.css";
import { EmptyState, SectionCard, StatusBadge } from "./CrmUI";
import { emitCategoriesChanged } from "../../services/siteSettingsService";
import { allowedCategoryDecisions, decideCategoryApproval, listCategoryApprovals, submitCategoryApproval } from "../../services/categoryApprovalService";

const TITLES = {MAKER: "Maker · My proposals", REVIEWER: "Reviewer · Verification queue", APPROVER: "Approver · Final approval queue"};
const LABELS = {verify: "Verify and forward", approve: "Approve and create", reject: "Reject request"};
const date = value => value ? new Date(value).toLocaleString() : "—";

export default function CategoryApprovalWorkspace({stage, request, iconOptions, onPolicyRefresh}) {
  const [queue, setQueue] = useState(null);
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0);
  const [name, setName] = useState("");
  const [iconKey, setIconKey] = useState("package");
  const [selected, setSelected] = useState(null);
  const [decision, setDecision] = useState("");
  const [note, setNote] = useState("");
  const [otp, setOtp] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);

  useEffect(() => {
    let active = true;
    setQueue(null);
    listCategoryApprovals(request, page).then(data => {
      if (active) setQueue(data);
    }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; };
  }, [request, page, reload, stage]);

  function refresh() {
    setSelected(null); setDecision(""); setNote(""); setOtp("");
    setPage(1); setReload(v => v + 1);
  }

  async function save(event) {
    event.preventDefault();
    if (inFlight.current || !note.trim() || !/^[0-9]{6}$/.test(otp) || (stage !== "MAKER" && (!selected || !decision))) return;
    inFlight.current = true; setBusy(true); setError(""); setNotice("");
    try {
      const result = stage === "MAKER"
        ? await submitCategoryApproval(request, {name, iconKey, reason: note, otp})
        : await decideCategoryApproval(request, selected, stage, decision, note, otp);
      if (stage === "MAKER") { setName(""); setIconKey("package"); }
      setNotice(`Request #${result.id}: ${result.status.replaceAll("_", " ")}.${result.status === "APPLIED" ? " Category created." : ""}`);
      if (result.status === "APPLIED") emitCategoriesChanged();
      refresh();
    } catch (err) {
      setError(err.message || "Request failed. Refresh the queue before retrying.");
      if (err.status === 404 || err.status === 409 || (err.status === 403 && !String(err.payload?.code || "").startsWith("step_up"))) { refresh(); onPolicyRefresh(); }
    } finally {
      setOtp(""); inFlight.current = false; setBusy(false);
    }
  }

  const proof = <>
    <label className="crm-form-field"><span>{stage === "MAKER" ? "Business justification" : "Decision note"} *</span><textarea required maxLength={500} rows={3} value={note} onChange={e => setNote(e.target.value)} disabled={busy}/></label>
    <label className="crm-form-field"><span>Fresh authenticator code *</span><input required type="password" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} value={otp} onChange={e => setOtp(e.target.value.replace(/[^0-9]/g, "").slice(0,6))} disabled={busy}/></label>
    <p className="crm-approval-security-note"><ShieldCheck size={18} aria-hidden="true"/><span>Use a new six-digit authenticator code for each submission or decision. Requests expire after 24 hours. Rejected proposals must be submitted again by the Maker.</span></p>
  </>;

  return <SectionCard className="crm-approval-workspace" title={TITLES[stage]} subtitle="Three different employees must complete the workflow. Only final approval creates a category." action={<button className="crm-button crm-button-secondary" type="button" disabled={busy} onClick={() => {setError(""); refresh(); onPolicyRefresh();}}><RefreshCw size={14} aria-hidden="true"/> Refresh queue</button>}>
    <div className="crm-approval-body">
      <ol className="crm-approval-steps" aria-label="Approval workflow">{["MAKER", "REVIEWER", "APPROVER"].map((role, index) => <li key={role} className={stage === role ? "is-current" : ""} aria-current={stage === role ? "step" : undefined}><span className="crm-approval-step-number">{index + 1}</span><span><strong>{["Maker", "Reviewer", "Approver"][index]}</strong><small>{["Submit proposal", "Verify evidence", "Final decision"][index]}</small></span></li>)}</ol>
    {notice && <div className="crm-success-banner" role="status">{notice}</div>}
    {error && <div className="crm-error-banner" role="alert">{error}</div>}
    {stage === "MAKER" && <form className="crm-approval-form" onSubmit={save}>
      <div className="crm-approval-panel-heading"><FilePlus2 size={19} aria-hidden="true"/><div><h3>Create category proposal</h3><p>Submit a new category for independent review.</p></div></div>
      <div className="crm-approval-fields">
      <label className="crm-form-field"><span>Category name *</span><input required maxLength={60} value={name} onChange={e => setName(e.target.value)} disabled={busy}/></label>
      <label className="crm-form-field"><span>Navigation icon</span><select value={iconKey} onChange={e => setIconKey(e.target.value)} disabled={busy}>{iconOptions.map(icon => <option key={icon}>{icon}</option>)}</select></label>
      </div>
      {proof}
      <div className="crm-approval-actions"><button className="crm-button crm-button-primary" type="submit" disabled={busy || !name.trim() || !note.trim() || otp.length !== 6}>{busy ? "Submitting…" : "Submit for review"}</button></div>
    </form>}
    <div className="crm-approval-queue-heading"><h3>{stage === "MAKER" ? "My proposal history" : "Awaiting your decision"}</h3>{queue && <span>{queue.count} requests</span>}</div>
    {!queue ? <p className="crm-loading" role="status">Queue unavailable or loading. Refresh to retry.</p> : queue.results.length === 0 ? <EmptyState title="No proposals on this page" message="Refresh the queue to check for new requests."/> : <div className="crm-table-wrap crm-approval-table-wrap" tabIndex={0} role="region" aria-label="Category approval requests"><table className="crm-table crm-approval-table"><thead><tr><th>Request</th><th>Proposal</th><th>Evidence and decisions</th><th>Status / expiry</th><th>Action</th></tr></thead><tbody>{queue.results.map(row => {
      const expired = ["PENDING_REVIEW", "PENDING_APPROVAL"].includes(row.status) && Date.parse(row.expires_at) <= Date.now();
      return <tr key={row.id} className={selected?.id === row.id ? "is-selected" : ""}><td>#{row.id}<br/>{date(row.created_at)}</td><td><strong>{row.payload.name}</strong><br/>Icon: {row.payload.iconKey || "—"}<br/>Active: {row.payload.active ? "Yes" : "No"}</td><td>Maker #{row.maker_id}: {row.maker_reason}<br/>{row.reviewer_id && <>Reviewer #{row.reviewer_id}: {row.review_note}<br/></>}{row.approver_id && <>Approver #{row.approver_id}: {row.approval_note}<br/></>}</td><td><StatusBadge status={expired ? "Expired" : row.status.replaceAll("_", " ")}/><br/>{date(row.expires_at)}{row.result_id && <><br/>Category #{row.result_id}</>}</td><td>{!expired && allowedCategoryDecisions(stage, row.status).length > 0 && <button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={() => {setSelected(row); setDecision(""); setNote(""); setOtp("");}}>Inspect and decide</button>}{stage === "MAKER" && (row.status === "REJECTED" || expired) && <button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={() => {setName(row.payload.name); setIconKey(iconOptions.includes(row.payload.iconKey) ? row.payload.iconKey : "package"); setNote(""); setOtp("");}}>Copy to new proposal</button>}</td></tr>;
    })}</tbody></table></div>}
    {queue && <div className="crm-approval-pagination"><button type="button" className="crm-button crm-button-secondary" disabled={busy || page <= 1} onClick={() => {setSelected(null); setDecision(""); setNote(""); setOtp(""); setPage(p => p-1);}}>Previous</button><span>Page {page} · {queue.count} requests</span><button type="button" className="crm-button crm-button-secondary" disabled={busy || !queue.next} onClick={() => {setSelected(null); setDecision(""); setNote(""); setOtp(""); setPage(p => p+1);}}>Next</button></div>}
    {selected && stage !== "MAKER" && <form className="crm-approval-form crm-approval-decision" onSubmit={save}>
      <div className="crm-approval-panel-heading"><ClipboardCheck size={19} aria-hidden="true"/><div><h3>Decision for #{selected.id} — {selected.payload.name}</h3><p>Inspect the proposal before recording your decision.</p></div></div>
      <div className="crm-approval-evidence"><p><strong>Requested by #{selected.maker_id}</strong>{selected.maker_reason}</p>
      {selected.reviewer_id && <p><strong>Reviewed by #{selected.reviewer_id}</strong>{selected.review_note}</p>}</div>
      <label className="crm-form-field"><span>Decision *</span><select required value={decision} onChange={e => setDecision(e.target.value)} disabled={busy}><option value="">Choose a decision</option>{allowedCategoryDecisions(stage, selected.status).map(value => <option key={value} value={value}>{LABELS[value]}</option>)}</select></label>
      {proof}
      <div className="crm-approval-actions"><button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={() => {setSelected(null); setDecision(""); setNote(""); setOtp("");}}>Cancel</button><button type="submit" className={`crm-button crm-button-primary${decision === "reject" ? " crm-approval-reject" : ""}`} disabled={busy || !decision || !note.trim() || otp.length !== 6}>{busy ? "Processing…" : LABELS[decision] || "Submit decision"}</button></div>
    </form>}
    </div>
  </SectionCard>;
}
