import { useMemo, useRef, useState } from 'react';
import { RefreshCw, Search, ShieldCheck, MessageSquare, Star } from 'lucide-react';
import { useApprovalResource } from '../../hooks/useApprovalResource';
import { isApprovalExpired, hasApprovalDeadlinePassed } from '../../services/approvalExpiry';
import { useCurrentTime } from '../../hooks/useCurrentTime';
import { SectionCard, StatusBadge, EmptyState } from './CrmUI';
import { reviewTargets, reviewQueue, reviewPayload, submitReview, decideReview, reviewDecisions, VIOLATIONS, label } from '../../services/reviewApproval';
import { createWriteRequestIdentity } from '../../services/writeRequestIdentity';
import { reviewSubmissionBlocker } from '../../services/reviewWorkspacePresentation';
import '../../styles/review-workspace.css';

function Pager({ page, data, change, busy, description }) {
  if (!data || (page === 1 && !data.next)) return null;
  return <nav className="review-pager" aria-label={description}>
    <button type="button" disabled={busy || page === 1} className="crm-button crm-button-secondary" onClick={() => change(page - 1)}>Previous</button>
    <span>Page {page}</span>
    <button type="button" disabled={busy || !data.next} className="crm-button crm-button-secondary" onClick={() => change(page + 1)}>Next</button>
  </nav>;
}

function ReviewEvidence({ evidence: ev }) {
  return <article className="review-evidence-card">
    <div className="review-evidence-heading">
      <div><small>Product</small><h3>{ev.product_name}</h3></div>
      <StatusBadge status={ev.status} />
    </div>
    <div className="review-rating" aria-label={`Rating ${ev.rating} out of 5`}>
      <span aria-hidden="true">{Array.from({ length: 5 }, (_, i) => <Star key={i} size={16} fill={i < ev.rating ? 'currentColor' : 'none'} className={i < ev.rating ? 'review-star-filled' : 'review-star-empty'} />)}</span>
      <strong>{ev.rating}/5</strong>
    </div>
    <div className="review-quote"><small>Customer · {ev.reviewer_name}</small><h4>{ev.title}</h4><p>{ev.comment}</p></div>
    <div className={`review-purchase ${ev.purchase ? 'review-purchase-verified' : ''}`}>
      <ShieldCheck size={18} aria-hidden="true" />
      <div>{ev.purchase ? <><strong>Verified delivered purchase</strong><p>{ev.purchase.order_number} · Delivery approval #{ev.purchase.delivery_approval_id}</p></> : <><strong>Delivery evidence unavailable</strong><p>Publication prohibited.</p></>}</div>
    </div>
  </article>;
}

export default function ReviewApprovalWorkspace({ stage, request, onApplied }) {
  const now = useCurrentTime();
  const [page, setPage] = useState(1), [qpage, setQpage] = useState(1), [search, setSearch] = useState(''), [query, setQuery] = useState(''), [reload, setReload] = useState(0), [target, setTarget] = useState(null), [selected, setSelected] = useState(null), [action, setAction] = useState(''), [violation, setViolation] = useState(''), [decision, setDecision] = useState(''), [note, setNote] = useState(''), [otp, setOtp] = useState(''), [busy, setBusy] = useState(false), [error, setError] = useState(''), [notice, setNotice] = useState('');
  const identity = useRef(null), inFlight = useRef(false);
  if (identity.current === null) { identity.current = createWriteRequestIdentity(); }
  const targetsRequestKey = useMemo(() => ({ args: [request, page, query], scope: [stage, request, page, query, reload], enabled: stage === 'MAKER' }), [stage, request, page, query, reload]);
  const { data: targets, error: targetsError } = useApprovalResource(reviewTargets, targetsRequestKey, setError, 'Request unavailable.');
  const queueRequestKey = useMemo(() => ({ args: [request, qpage], scope: [stage, request, qpage, reload], enabled: true }), [stage, request, qpage, reload]);
  const { data: queue, error: queueError } = useApprovalResource(reviewQueue, queueRequestKey, setError, 'Request unavailable.');
  function clear() { setTarget(null); setSelected(null); setAction(''); setViolation(''); setDecision(''); setNote(''); setOtp(''); }
  const allowed = selected && !isApprovalExpired(selected.expires_at, now) ? reviewDecisions(stage, selected.status) : [];
  const blocker = reviewSubmissionBlocker({ target, action, violation, selected, allowed, decision, note, otp, busy });
  async function submit(e) {
    e.preventDefault();
    if (!target && hasApprovalDeadlinePassed(selected?.expires_at)) return;
    if (inFlight.current || blocker) return;
    inFlight.current = true; setBusy(true); setError(''); setNotice('');
    try {
      const key = identity.current.keyFor(stage, target ? [action, reviewPayload(target, action, violation), note.trim()] : [selected.id, decision, note.trim()]);
      const r = target ? await submitReview(request, target, action, violation, note, otp, key) : await decideReview(request, selected, stage, decision, note, otp, key);
      identity.current.clear(); setNotice(`Last submission: approval #${r.id} · ${label(r.status)}`); clear(); setReload(v => v + 1); onApplied?.();
    } catch (e) { setError(e.message || 'Moderation failed.'); if (e.status === 409) { clear(); setReload(v => v + 1); } }
    finally { setOtp(''); setBusy(false); inFlight.current = false; }
  }
  const ev = target || selected?.payload?.evidence;
  return <div className="review-workspace">
    <div className="review-workspace-toolbar">
      <div><strong>Moderation workspace</strong><span className="review-stage">{stage}</span></div>
      <button type="button" disabled={busy} className="crm-button crm-button-secondary" onClick={() => { clear(); setError(''); setNotice(''); setReload(v => v + 1); }}><RefreshCw size={14} /> Refresh queue</button>
    </div>
    {error && <div role="alert" className="crm-notice crm-notice-error">{error}</div>}
    {notice && <div role="status" className="crm-notice crm-notice-success">{notice}</div>}
    <div className="review-workspace-columns">
      <div className="review-column">
        {stage === 'MAKER' && <SectionCard title="Moderation queue" action={targets && <span className="review-count">{targets.count} eligible</span>} className="review-panel">
          <div className="review-panel-body">
            <form className="review-search" onSubmit={e => { e.preventDefault(); clear(); setPage(1); setQuery(search.trim()); }}>
              <label className="crm-form-field"><span>Search product or title</span><input type="search" value={search} maxLength={100} disabled={busy} onChange={e => setSearch(e.target.value)} placeholder="Product or review title" /></label>
              <button type="submit" disabled={busy} className="crm-button crm-button-secondary"><Search size={14} /> Search</button>
            </form>
            <label className="crm-form-field"><span>Review to moderate</span><select disabled={busy || !targets?.results.length} value={target?.review_id || ''} onChange={e => { clear(); const t = targets?.results.find(r => String(r.review_id) === e.target.value); if (t) { setTarget(t); setAction(t.allowed_actions[0]); } }}>
              <option value="">{targetsError ? 'Reviews unavailable' : !targets ? 'Loading reviews…' : targets.results.length ? 'Choose review' : 'No eligible reviews'}</option>
              {targets?.results.map(t => <option key={t.review_id} value={t.review_id}>#{t.review_id} · {t.product_name} · {t.title} ({t.rating}/5)</option>)}
            </select></label>
            {targets && !targets.results.length && <p className="review-help">No eligible reviews match this search. Try another search or refresh the queue.</p>}
            <Pager page={page} data={targets} change={p => { clear(); setPage(p); }} busy={busy} description="Eligible review pages" />
          </div>
        </SectionCard>}
        <SectionCard title={stage === 'MAKER' ? 'My proposals' : 'Approval queue'} action={queue && <span className="review-count">{queue.count} records</span>} className="review-panel">
          <div className="review-panel-body">
            <div className="review-queue-list">
              {queue?.results.map(r => <button type="button" key={r.id} disabled={busy} aria-pressed={selected?.id === r.id} className="review-queue-item" onClick={() => { clear(); setSelected(r); }}>
                <span className="review-queue-heading"><strong>#{r.id} · {r.payload.evidence.product_name}</strong><StatusBadge status={label(r.status)} /></span><span>{label(r.action)}</span>
              </button>)}
              {!queue?.results.length && <EmptyState title={queueError ? 'Queue unavailable' : queue ? 'No proposals' : 'Loading queue…'} message={queueError ? 'Refresh the queue to try again.' : queue ? 'Moderation proposals will appear here.' : ''} />}
            </div>
            <Pager page={qpage} data={queue} change={p => { clear(); setQpage(p); }} busy={busy} description="Approval proposal pages" />
          </div>
        </SectionCard>
      </div>
      <div className="review-column">
        <SectionCard title="Review evidence" className="review-panel">
          <div className="review-panel-body">{ev ? <ReviewEvidence evidence={ev} /> : <div className="review-empty"><MessageSquare size={26} aria-hidden="true" /><strong>No review selected</strong><p>Select a review or proposal to inspect the original customer content.</p></div>}</div>
        </SectionCard>
        {ev && <SectionCard title={target ? 'Prepare moderation proposal' : 'Approval decision'} className="review-panel">
          <form className="review-panel-body review-form" onSubmit={submit}>
            {target && <><label className="crm-form-field"><span>Operation</span><select disabled={busy} value={action} onChange={e => { setAction(e.target.value); setViolation(''); }}>{target.allowed_actions.map(a => <option key={a} value={a}>{label(a)}</option>)}</select></label>
              {action === 'WITHHOLD_REVIEW' && <label className="crm-form-field"><span>Content-policy violation *</span><select required value={violation} disabled={busy} onChange={e => setViolation(e.target.value)}><option value="">Choose policy violation</option>{VIOLATIONS.map(v => <option key={v} value={v}>{label(v)}</option>)}</select></label>}</>}
            {selected && <div className="review-proposal-summary"><div className="review-evidence-heading"><strong>{label(selected.action)}</strong><StatusBadge status={label(selected.status)} /></div>{selected.payload.violation && <p>{label(selected.payload.violation)}</p>}<p><strong>Maker:</strong> {selected.maker_reason}</p>{selected.review_note && <p><strong>Reviewer:</strong> {selected.review_note}</p>}</div>}
            {allowed.length > 0 && <label className="crm-form-field"><span>Decision</span><select required disabled={busy} value={decision} onChange={e => setDecision(e.target.value)}><option value="">Choose decision</option>{allowed.map(d => <option key={d} value={d}>{d}</option>)}</select></label>}
            {(target || allowed.length > 0) ? <>
              <label className="crm-form-field"><span>Reason / evidence *</span><textarea required rows={3} minLength={target ? 10 : 1} maxLength={500} disabled={busy} value={note} onChange={e => setNote(e.target.value)} /><small className="review-field-note">{note.length}/500 characters · Minimum {target ? 10 : 1}</small></label>
              <label className="crm-form-field review-otp"><span>Fresh authenticator code *</span><input required type="password" autoComplete="one-time-code" inputMode="numeric" maxLength={6} value={otp} disabled={busy} onChange={e => setOtp(e.target.value.replace(/\D/g, '').slice(0, 6))} /></label>
              <p className="review-policy-note"><ShieldCheck size={17} aria-hidden="true" /><span>Do not withhold genuine criticism because of low ratings, returns or refunds. Staff cannot alter customer content or rating.</span></p>
              <div className="review-submit"><button type="submit" className="crm-button crm-button-primary" disabled={Boolean(blocker)} aria-describedby="review-submit-help">{busy ? 'Submitting…' : target ? 'Submit for review' : 'Submit decision'}</button><p id="review-submit-help" className="review-help" role="status">{blocker || 'Ready to submit for independent moderation.'}</p></div>
            </> : <p className="review-help">No decision is available for this proposal at your current approval stage.</p>}
          </form>
        </SectionCard>}
      </div>
    </div>
  </div>;
}
