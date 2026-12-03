import { useApprovalResource } from "../../hooks/useApprovalResource";
import { isApprovalExpired } from "../../services/approvalExpiry";
import { useCurrentTime } from "../../hooks/useCurrentTime";
import { useMemo, useRef, useState } from "react";
import { ClipboardCheck, FilePlus2, RefreshCw, ShieldCheck } from "lucide-react";
import "../../styles/category-approval.css";
import { EmptyState, SectionCard, StatusBadge } from "./CrmUI";
import { createWriteRequestIdentity } from "../../services/writeRequestIdentity";
import { emitCategoriesChanged } from "../../services/siteSettingsService";
import { allowedCategoryDecisions, decideCategoryApproval, listCategoryApprovals, submitCategoryApproval, submitCategoryStatusApproval } from "../../services/categoryApprovalService";

const TITLES = {MAKER: "Maker · My proposals", REVIEWER: "Reviewer · Verification queue", APPROVER: "Approver · Final approval queue"};
const LABELS = {verify: "Verify and forward", approve: "Approve and apply", reject: "Reject request"};
const date = value => value ? new Date(value).toLocaleString() : "—";

export default function CategoryApprovalWorkspace({stage, request, iconOptions, categories = [], onPolicyRefresh}) {
  const now = useCurrentTime();
  const [page, setPage] = useState(1);
  const [reload, setReload] = useState(0);
  const [name, setName] = useState("");
  const [operation, setOperation] = useState("CREATE");
  const [categoryId, setCategoryId] = useState("");
  const target = categories.find(category => String(category.id) === categoryId);
  const [iconKey, setIconKey] = useState("package");
  const [selected, setSelected] = useState(null);
  const [decision, setDecision] = useState("");
  const [note, setNote] = useState("");
  const [otp, setOtp] = useState("");
  const [notice, setNotice] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const inFlight = useRef(false);
  const writeIdentity = useRef(null);
  if (writeIdentity.current === null) { writeIdentity.current = createWriteRequestIdentity(); }

  const queueRequestKey = useMemo(() => ({ args: [request, page], scope: [request, page, reload, stage], enabled: true }), [request, page, reload, stage]);
  const { data: queue } = useApprovalResource(listCategoryApprovals, queueRequestKey, setError, "Request unavailable.");

  function refresh() {
    setSelected(null); setDecision(""); setNote(""); setOtp("");
    setPage(1); setReload(v => v + 1);
  }

  async function save(event) {
    event.preventDefault();
    if (inFlight.current || (stage === "MAKER" && (operation === "CREATE" ? !name.trim() : !target)) || !note.trim() || !/^[0-9]{6}$/.test(otp) || (stage !== "MAKER" && (!selected || !decision || isApprovalExpired(selected.expires_at, Date.now())))) return;
    inFlight.current = true; setBusy(true); setError(""); setNotice("");
    try {
      // Do not rotate the key on an ambiguous network failure or a fresh OTP retry.
      const identityPayload = stage === "MAKER"
        ? (operation === "CREATE" ? [name.trim(), iconKey, note.trim()] : [target.id, target.active, note.trim()])
        : [selected.id, decision, note.trim()];
      const idempotencyKey = writeIdentity.current.keyFor(`${stage}:${stage === "MAKER" ? operation : "decision"}`, identityPayload);
      const result = stage === "MAKER"
        ? (operation === "CREATE" ? await submitCategoryApproval(request, {name, iconKey, reason: note, otp, idempotencyKey}) : await submitCategoryStatusApproval(request, {category: target, reason: note, otp, idempotencyKey}))
        : await decideCategoryApproval(request, selected, stage, decision, note, otp, idempotencyKey);
      writeIdentity.current.clear();
      if (stage === "MAKER") { setName(""); setIconKey("package"); setCategoryId(""); }
      setNotice(`Request #${result.id}: ${result.status.replaceAll("_", " ")}.${result.status === "APPLIED" ? " Category change applied." : ""}`);
      if (result.status === "APPLIED") emitCategoriesChanged();
      refresh();
    } catch (err) {
      setError(err.status === 0 || err.status >= 500 || err.payload?.code === "write_contention"
        ? "The outcome may be uncertain. Check the queue or retry the unchanged proposal with a fresh code; the same request ID will be used."
        : err.message || "Request failed. Refresh the queue before retrying.");
      if (err.status === 404 || (err.status === 409 && err.payload?.code !== "write_contention") || (err.status === 403 && !String(err.payload?.code || "").startsWith("step_up"))) { refresh(); emitCategoriesChanged(); onPolicyRefresh(); }
    } finally {
      setOtp(""); inFlight.current = false; setBusy(false);
    }
  }

  const proof = <>
    <label className="crm-form-field"><span>{stage === "MAKER" ? "Business justification" : "Decision note"} *</span><textarea required maxLength={500} rows={3} value={note} onChange={e => setNote(e.target.value)} disabled={busy}/></label>
    <label className="crm-form-field"><span>Fresh authenticator code *</span><input required type="password" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} value={otp} onChange={e => setOtp(e.target.value.replace(/[^0-9]/g, "").slice(0,6))} disabled={busy}/></label>
    <p className="crm-approval-security-note"><ShieldCheck size={18} aria-hidden="true"/><span>Use a new six-digit authenticator code for each submission or decision. Requests expire after 24 hours. Rejected proposals must be submitted again by the Maker.</span></p>
  </>;

  return <SectionCard className="crm-approval-workspace" title={TITLES[stage]} subtitle="Three different employees must complete the workflow. Only final approval creates a category or changes its status." action={<button className="crm-button crm-button-secondary" type="button" disabled={busy} onClick={() => {setError(""); refresh(); emitCategoriesChanged(); onPolicyRefresh();}}><RefreshCw size={14} aria-hidden="true"/> Refresh queue</button>}>
    <div className="crm-approval-body">
      <ol className="crm-approval-steps" aria-label="Approval workflow">{["MAKER", "REVIEWER", "APPROVER"].map((role, index) => <li key={role} className={stage === role ? "is-current" : ""} aria-current={stage === role ? "step" : undefined}><span className="crm-approval-step-number">{index + 1}</span><span><strong>{["Maker", "Reviewer", "Approver"][index]}</strong><small>{["Submit proposal", "Verify evidence", "Final decision"][index]}</small></span></li>)}</ol>
    {notice && <div className="crm-success-banner" role="status">{notice}</div>}
    {error && <div className="crm-error-banner" role="alert">{error}</div>}
    {stage === "MAKER" && <form className="crm-approval-form" onSubmit={save}>
      <div className="crm-approval-panel-heading"><FilePlus2 size={19} aria-hidden="true"/><div><h3>Category proposal</h3><p>Submit a new category or status change for independent review.</p></div></div>
      <label className="crm-form-field"><span>Requested operation *</span><select value={operation} disabled={busy} onChange={e => {setOperation(e.target.value); setCategoryId(""); setNote(""); setOtp("");}}><option value="CREATE">Create category</option><option value="SET_STATUS">Activate / deactivate category</option></select></label>
      {operation === "CREATE" ? <div className="crm-approval-fields">
      <label className="crm-form-field"><span>Category name *</span><input required maxLength={60} value={name} onChange={e => setName(e.target.value)} disabled={busy}/></label>
      <label className="crm-form-field"><span>Navigation icon</span><select value={iconKey} onChange={e => setIconKey(e.target.value)} disabled={busy}>{iconOptions.map(icon => <option key={icon}>{icon}</option>)}</select></label>
      </div> : <div className="crm-approval-fields"><label className="crm-form-field"><span>Existing category *</span><select required value={categoryId} disabled={busy} onChange={e => setCategoryId(e.target.value)}><option value="">Select category</option>{categories.map(category => <option key={category.id} value={String(category.id)}>{category.name} ({category.active ? "Active" : "Inactive"})</option>)}</select></label>{target && <div className="crm-approval-evidence"><p><strong>Proposed status</strong>{target.active ? "Active → Inactive (deactivate)" : "Inactive → Active (activate)"}</p></div>}</div>}
      {proof}
      <div className="crm-approval-actions"><button className="crm-button crm-button-primary" type="submit" disabled={busy || (operation === "CREATE" ? !name.trim() : !target) || !note.trim() || otp.length !== 6}>{busy ? "Submitting…" : "Submit for review"}</button></div>
    </form>}
    <div className="crm-approval-queue-heading"><h3>{stage === "MAKER" ? "My proposal history" : "Awaiting your decision"}</h3>{queue && <span>{queue.count} requests</span>}</div>
    {!queue ? <p className="crm-loading" role="status">Queue unavailable or loading. Refresh to retry.</p> : queue.results.length === 0 ? <EmptyState title="No proposals on this page" message="Refresh the queue to check for new requests."/> : <div className="crm-table-wrap crm-approval-table-wrap" tabIndex={0} role="region" aria-label="Category approval requests"><table className="crm-table crm-approval-table"><thead><tr><th>Request</th><th>Proposal</th><th>Evidence and decisions</th><th>Status / expiry</th><th>Action</th></tr></thead><tbody>{queue.results.map(row => {
      const expired = ["PENDING_REVIEW", "PENDING_APPROVAL"].includes(row.status) && isApprovalExpired(row.expires_at, now);
      return <tr key={row.id} className={selected?.id === row.id ? "is-selected" : ""}><td>#{row.id}<br/>{date(row.created_at)}</td><td><strong>{row.payload.name}</strong><br/>{row.action === "SET_STATUS" ? <>Category #{row.payload.category_id}<br/>{row.payload.expected_active ? "Active" : "Inactive"} → {row.payload.active ? "Active" : "Inactive"}</> : <>Create category<br/>Icon: {row.payload.iconKey || "—"}<br/>Active: {row.payload.active ? "Yes" : "No"}</>}</td><td>Maker #{row.maker_id}: {row.maker_reason}<br/>{row.reviewer_id && <>Reviewer #{row.reviewer_id}: {row.review_note}<br/></>}{row.approver_id && <>Approver #{row.approver_id}: {row.approval_note}<br/></>}</td><td><StatusBadge status={expired ? "Expired" : row.status.replaceAll("_", " ")}/><br/>{date(row.expires_at)}{row.result_id && <><br/>Category #{row.result_id}</>}</td><td>{!expired && allowedCategoryDecisions(stage, row.status).length > 0 && <button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={() => {setSelected(row); setDecision(""); setNote(""); setOtp("");}}>Inspect and decide</button>}{stage === "MAKER" && row.action !== "SET_STATUS" && (row.status === "REJECTED" || expired) && <button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={() => {setOperation("CREATE"); setName(row.payload.name); setIconKey(iconOptions.includes(row.payload.iconKey) ? row.payload.iconKey : "package"); setNote(""); setOtp("");}}>Copy to new proposal</button>}</td></tr>;
    })}</tbody></table></div>}
    {queue && <div className="crm-approval-pagination"><button type="button" className="crm-button crm-button-secondary" disabled={busy || page <= 1} onClick={() => {setSelected(null); setDecision(""); setNote(""); setOtp(""); setPage(p => p-1);}}>Previous</button><span>Page {page} · {queue.count} requests</span><button type="button" className="crm-button crm-button-secondary" disabled={busy || !queue.next} onClick={() => {setSelected(null); setDecision(""); setNote(""); setOtp(""); setPage(p => p+1);}}>Next</button></div>}
    {selected && stage !== "MAKER" && !isApprovalExpired(selected.expires_at, now) && <form className="crm-approval-form crm-approval-decision" onSubmit={save}>
      <div className="crm-approval-panel-heading"><ClipboardCheck size={19} aria-hidden="true"/><div><h3>Decision for #{selected.id} — {selected.payload.name}</h3><p>Inspect the proposal before recording your decision.</p></div></div>
      <div className="crm-approval-evidence">{selected.action === "SET_STATUS" && <p><strong>Category #{selected.payload.category_id} · requested status change</strong>{selected.payload.expected_active ? "Active" : "Inactive"} → {selected.payload.active ? "Active" : "Inactive"}</p>}<p><strong>Requested by #{selected.maker_id}</strong>{selected.maker_reason}</p>
      {selected.reviewer_id && <p><strong>Reviewed by #{selected.reviewer_id}</strong>{selected.review_note}</p>}</div>
      <label className="crm-form-field"><span>Decision *</span><select required value={decision} onChange={e => setDecision(e.target.value)} disabled={busy}><option value="">Choose a decision</option>{allowedCategoryDecisions(stage, selected.status).map(value => <option key={value} value={value}>{LABELS[value]}</option>)}</select></label>
      {proof}
      <div className="crm-approval-actions"><button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={() => {setSelected(null); setDecision(""); setNote(""); setOtp("");}}>Cancel</button><button type="submit" className={`crm-button crm-button-primary${decision === "reject" ? " crm-approval-reject" : ""}`} disabled={busy || !decision || !note.trim() || otp.length !== 6}>{busy ? "Processing…" : LABELS[decision] || "Submit decision"}</button></div>
    </form>}
    </div>
  </SectionCard>;
}
