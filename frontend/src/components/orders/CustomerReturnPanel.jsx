import { useMemo, useRef, useState } from 'react';
import { Check, ChevronDown, Clock, Package, RefreshCw, RotateCcw } from 'lucide-react';
import { useApprovalResource } from '../../hooks/useApprovalResource';
import { customerReturns, createCustomerReturn, REASONS } from '../../services/returnApproval';
import { formatRefundAmount, refundPresentation, returnPresentation } from '../../services/customerReturnPresentation';
import '../../styles/customer-returns.css';

const label = s => String(s || '').replaceAll('_', ' ');
const refundSteps = ['Authorized', 'Gateway verification', 'Processed'];

function RefundSummary({ record }) {
  const status = refundPresentation(record.return_refund_state);
  return <div className="crp-refund">
    <div className="crp-refund-heading">
      <div><span className="crp-muted">Test refund amount</span><strong className="crp-amount">{formatRefundAmount(record.return_refund_amount_paise)}</strong></div>
      <span className={`crp-badge crp-${status.tone}`}>{status.tone === 'success' ? <Check size={14} aria-hidden="true"/> : <Clock size={14} aria-hidden="true"/>}{status.title}</span>
    </div>
    {status.step >= 0 && <ol className="crp-progress" aria-label="Refund progress">
      {refundSteps.map((step, index) => {
        const done = index < status.step || status.step === 2;
        const current = index === status.step && !done;
        return <li key={step} className={done ? 'is-complete' : current ? 'is-current' : ''} aria-current={current ? 'step' : undefined}>
          <span className="crp-step-icon" aria-hidden="true">{done ? <Check size={15}/> : index + 1}</span>
          <span>{step}<small>{done ? 'Complete' : current ? (record.return_refund_state === 'REVIEW' ? 'Under review' : 'Current stage') : 'Not confirmed'}</small></span>
        </li>;
      })}
    </ol>}
    <p className="crp-refund-note">{status.detail}</p>
    <p className="crp-test-note">Test mode only — no real money is transferred.</p>
  </div>;
}

function ReturnRecord({ record, order }) {
  const status = returnPresentation(record.status);
  const product = order.items?.find(item => String(item.productId ?? item.product_id) === String(record.product_id));
  return <article className="crp-record">
    <div className="crp-record-header"><h4>Return #{record.id}</h4><span className={`crp-badge crp-${status.tone}`}>{status.title}</span></div>
    <div className="crp-product"><Package size={19} aria-hidden="true"/><div><strong>{product?.name || `Product #${record.product_id}`}</strong><span>{record.quantity} unit(s) · {label(record.preferred_resolution)}</span></div></div>
    {record.received_quantity !== undefined && <p className="crp-muted">Warehouse received: {record.received_quantity} unit(s).</p>}
    {record.return_refund_state && <RefundSummary record={record}/>}
    {record.replacement_order_number && <div className="crp-note"><strong>Replacement {record.replacement_order_number}</strong><p>{label(record.replacement_order_status)} · No additional payment due.</p></div>}
    {record.status === 'INSPECTED' && <p className="crp-note">Inspection complete. Refund or replacement is not yet authorized.</p>}
  </article>;
}

export default function CustomerReturnPanel({ order, request }) {
  return <ReturnPanel key={String(order.id)} order={order} request={request}/>;
}
function ReturnPanel({ order, request }) {
  const [open, setOpen] = useState(false), [product, setProduct] = useState(''), [form, setForm] = useState({ quantity: '1', reason: 'DAMAGED', description: '', preferred_resolution: 'REFUND' }), [actionError, setError] = useState(''), [notice, setNotice] = useState(''), [busy, setBusy] = useState(false), [reload, setReload] = useState(0);
  const inFlight = useRef(false);
  const orderId = order.id;
  const key = useMemo(() => ({ enabled: open, args: [request, orderId], scope: [request, orderId, open, reload] }), [request, orderId, open, reload]);
  const { data, error: loadError } = useApprovalResource(customerReturns, key, undefined, 'Returns unavailable.');
  const error = actionError || loadError;
  const item = data?.items.find(i => String(i.product_id) === product);
  const refresh = () => { setError(''); setReload(v => v + 1); };
  async function submit(e) {
    e.preventDefault();
    if (inFlight.current || !item) return;
    inFlight.current = true; setBusy(true); setError(''); setNotice('');
    try {
      const result = await createCustomerReturn(request, order.id, item, form);
      setNotice(`Return #${result.id} recorded. Awaiting staff eligibility approval.`);
      setProduct(''); setForm(f => ({ ...f, description: '', quantity: '1' })); setReload(v => v + 1);
    } catch (e) { setError(e.message || 'Return request failed.'); }
    finally { inFlight.current = false; setBusy(false); }
  }
  return <section className="crp-panel" aria-label={`Returns and refunds for ${order.id}`}>
    <div className="crp-header">
      <div className="crp-title"><span className="crp-header-icon"><RotateCcw size={20} aria-hidden="true"/></span><div><h3>Returns &amp; refunds</h3><p>Track a return or request help with this order.</p></div></div>
      <button type="button" className="crp-button" aria-expanded={open} disabled={busy} onClick={() => { setError(''); setOpen(v => !v); }}>{open ? 'Hide details' : 'Request or view return'}<ChevronDown size={16} aria-hidden="true" className={open ? 'crp-chevron-open' : ''}/></button>
    </div>
    {open && <div className="crp-content">
      <div className="crp-toolbar"><p className="crp-muted">Order {order.id}</p><button type="button" className="crp-button" disabled={busy || (!data && !loadError)} onClick={refresh}><RefreshCw size={14} aria-hidden="true"/> Refresh status</button></div>
      {error && <p role="alert" className="crp-message crp-attention">{error}</p>}
      {notice && <p role="status" className="crp-message crp-success">{notice}</p>}
      {!data && !error && <p role="status" className="crp-empty">Loading return details…</p>}
      {data && <>
        <div className="crp-records">{data.requests.map(r => <ReturnRecord key={r.id} record={r} order={order}/>)}</div>
        {data.eligible ? <form className="crp-form" onSubmit={submit}>
          <h4>Request a return</h4><p className="crp-note">Local test policy: request within 7 days of delivery. One request per purchased product; contact support for further requests. Approval is not a refund or courier booking.</p>
          <label>Product<select required value={product} disabled={busy} onChange={e => { setProduct(e.target.value); setForm(f => ({ ...f, quantity: '1' })); }}><option value="">Choose product</option>{data.items.map(i => <option key={i.product_id} value={i.product_id}>{i.name} ({i.quantity} purchased)</option>)}</select></label>
          <label>Quantity<input required type="number" min="1" max={item?.quantity || 1} value={form.quantity} disabled={busy || !item} onChange={e => setForm(f => ({ ...f, quantity: e.target.value }))}/></label>
          <label>Reason<select disabled={busy} value={form.reason} onChange={e => setForm(f => ({ ...f, reason: e.target.value }))}>{REASONS.map(r => <option key={r} value={r}>{label(r)}</option>)}</select></label>
          <label>Preferred resolution<select value={form.preferred_resolution} disabled={busy} onChange={e => setForm(f => ({ ...f, preferred_resolution: e.target.value }))}><option value="REFUND">Refund</option><option value="REPLACEMENT">Replacement</option></select></label>
          <label className="crp-wide">Issue description<textarea required minLength={3} maxLength={1000} rows={3} disabled={busy} value={form.description} onChange={e => setForm(f => ({ ...f, description: e.target.value }))}/></label>
          <button className="crp-button crp-primary" disabled={busy || !item}>{busy ? 'Submitting…' : 'Submit return request'}</button>
        </form> : <p className="crp-empty">No additional products eligible. Contact customer support if needed.</p>}
      </>}
    </div>}
  </section>;
}
