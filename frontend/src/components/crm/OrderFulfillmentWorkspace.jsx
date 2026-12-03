import { useApprovalResource } from "../../hooks/useApprovalResource";
import { isApprovalExpired } from "../../services/approvalExpiry";
import { useCurrentTime } from "../../hooks/useCurrentTime";
import {useMemo, useRef,useState} from 'react';
import {ArrowRight, RefreshCw, ShieldCheck} from 'lucide-react';
import {SectionCard,EmptyState,StatusBadge} from './CrmUI';
import {createWriteRequestIdentity} from '../../services/writeRequestIdentity';
import {listFulfillmentTargets,listFulfillmentApprovals,fulfillmentPayload,submitFulfillment,fulfillmentDecisions,decideFulfillment,orderApprovalAction,FULFILLMENT_ACTION,CANCEL_ACTION,REFUND_ACTION,PACKED_CANCEL_ACTION,PACKED_REFUND_ACTION,isPackedAction,isRefundAction,isCancellationAction} from '../../services/orderFulfillmentApproval';
import '../../styles/category-approval.css';

const labels={MAKER:'Order Maker · Fulfillment & cancellation',REVIEWER:'Order Reviewer · Verification queue',APPROVER:'Order Approver · Final authorization'};
const decisionLabel=(decision,data)=>decision==='approve'?(isRefundAction(data?.action)?'Authorize test refund':isCancellationAction(data?.action)?'Authorize cancellation':'Authorize fulfillment'):decision==='verify'?'Verify and forward':decision==='reject'?'Reject':'Submit decision';
const stateLabel=value=>String(value||'').toLowerCase().replace(/^./,c=>c.toUpperCase());
const expired=(row, now) =>isApprovalExpired(row.expires_at, now);
function Evidence({data,onInspect}) {
  return <div className="crm-approval-evidence crm-fulfillment-evidence">
    <div className="crm-fulfillment-evidence-heading"><h3>{data.order_number}</h3><button type="button" className="crm-button crm-button-secondary" onClick={()=>onInspect(data.order_number)}>Full order details</button></div>
    <div className="crm-fulfillment-facts">
      <div><span>Payment evidence</span><strong>{data.payment}</strong><small>₹{data.amount}</small></div>
      <div><span>Stock allocation</span><strong>{data.allocation_state}</strong><small>#{data.allocation_id}</small></div>
    </div>
    <p><strong>Destination</strong> {[data.city,data.state,data.postal_code].filter(Boolean).join(', ')}</p>
    <div className="crm-table-wrap"><table className="crm-table crm-fulfillment-items"><thead><tr><th>Product / SKU</th><th>Qty</th></tr></thead><tbody>{data.items?.map(item=><tr key={item.id}><td>{item.name}<small>{item.sku}</small></td><td>{item.quantity}</td></tr>)}</tbody></table></div>
    {isCancellationAction(data.action)&&<div className="crm-fulfillment-facts"><div><span>Stock to restore</span><strong>{data.restore_units} units</strong></div><div><span>Coupon usage</span><strong>{data.coupon_id?"Release one redemption":"No coupon"}</strong><small>{isRefundAction(data.action)?`Full refund ₹${(data.refund_amount_paise/100).toFixed(2)}; restoration only after verified processing.`:"No payment refund required for COD."}</small></div></div>}
    {isPackedAction(data.action)&&<div className="crm-fulfillment-facts"><div><span>Packed shipment</span><strong>{data.carrier} · {data.tracking_number}</strong><small>Packing reference: {data.packing_reference}</small></div><div><span>Warehouse reconciliation</span><strong>{data.warehouse_reference||'Required before submission'}</strong><small>{data.all_items_saleable?'All items inspected and saleable (staff attestation)':'Verify that no goods have been handed to courier.'}</small></div></div>}
    <div className="crm-fulfillment-transition"><StatusBadge status={stateLabel(data.before)}/><ArrowRight size={15}/><StatusBadge status={stateLabel(data.after)}/></div>
  </div>;
}
function Pager({page,data,busy,change}){return <div className="crm-approval-pagination"><button type="button" className="crm-button crm-button-secondary" disabled={busy||page<=1} onClick={()=>change(page-1)}>Previous</button><span>Page {page}</span><button type="button" className="crm-button crm-button-secondary" disabled={busy||!data?.next} onClick={()=>change(page+1)}>Next</button></div>;}
export default function OrderFulfillmentWorkspace({stage,request,onApplied,onPolicyRefresh,onInspect,refundEnabled=false}){
  const now = useCurrentTime();
  const [operation,setOperation]=useState(FULFILLMENT_ACTION);
  const [search,setSearch]=useState(''),[query,setQuery]=useState(''),[targetPage,setTargetPage]=useState(1),[target,setTarget]=useState(null);
  const [page,setPage]=useState(1),[reload,setReload]=useState(0),[selected,setSelected]=useState(null),[decision,setDecision]=useState('');
  const [note,setNote]=useState(''),[otp,setOtp]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [warehouseReference,setWarehouseReference]=useState(''),[saleable,setSaleable]=useState(false);
  const warehouse={reference:warehouseReference,saleable};
  const warehouseReady=!isPackedAction(target?.action)||(saleable&&warehouseReference.trim().length>=3);
  const inFlight=useRef(false),identity=useRef(null);if (identity.current === null) { identity.current=createWriteRequestIdentity(); }
  const queueRequestKey = useMemo(() => ({ args: [request,page], scope: [request,page,reload,stage], enabled: true }), [request,page,reload,stage]);
  const { data: queue } = useApprovalResource(listFulfillmentApprovals, queueRequestKey, setError, 'Queue unavailable.');
  const targetsRequestKey = useMemo(() => ({ args: [request,query,targetPage,operation], scope: [request,query,targetPage,reload,stage,operation], enabled: stage === 'MAKER' }), [request,query,targetPage,reload,stage,operation]);
  const { data: targets } = useApprovalResource(listFulfillmentTargets, targetsRequestKey, setError, 'Orders unavailable.');
  function clear(){setSelected(null);setTarget(null);setDecision('');setNote('');setOtp('');setWarehouseReference('');setSaleable(false);}
  function refresh(){clear();setReload(v=>v+1);setPage(1);setTargetPage(1);}
  const allowed=selected&&!expired(selected, now)?fulfillmentDecisions(stage,selected.status):[];
  async function submit(event){event.preventDefault();if(stage !== 'MAKER' && isApprovalExpired(selected?.expires_at, Date.now()))return;if(inFlight.current||!note.trim()||!/^\d{6}$/.test(otp)|| (stage==='MAKER'?(!target||!warehouseReady):!allowed.includes(decision)))return;
    inFlight.current=true;setBusy(true);setError('');setNotice('');
    try{const key=identity.current.keyFor(stage,stage==='MAKER'?[orderApprovalAction(target),fulfillmentPayload(target,warehouse),note.trim()]:[selected.id,decision,note.trim()]);
      const result=stage==='MAKER'?await submitFulfillment(request,target,note,otp,key,warehouse):await decideFulfillment(request,selected,stage,decision,note,otp,key);
      identity.current.clear();setNotice(`Request #${result.id}: ${isRefundAction(result.action)&&result.status==='APPLIED'?'Refund authorized — waiting for gateway':result.status.replaceAll('_',' ')}`);refresh();if(result.status==='APPLIED')onApplied();
    }catch(e){const uncertain=e.status===0||e.status>=500||e.payload?.code==='write_contention';setError(uncertain?'Outcome uncertain. Check the queue or retry the unchanged request with a fresh OTP.':e.message||'Request failed.');if(!uncertain&&(e.status===409||e.status===404)){refresh();onPolicyRefresh();}}
    finally{inFlight.current=false;setBusy(false);setOtp('');}}
  const proof=<div className="crm-fulfillment-proof"><label className="crm-form-field"><span>{stage==='MAKER'?'Business reason':'Decision note'} *</span><textarea required rows={3} maxLength={500} value={note} disabled={busy} onChange={e=>setNote(e.target.value)}/></label><label className="crm-form-field"><span>Fresh authenticator code *</span><input type="password" placeholder="6-digit code" autoComplete="one-time-code" inputMode="numeric" required pattern="[0-9]{6}" maxLength={6} value={otp} disabled={busy} onChange={e=>setOtp(e.target.value.replace(/\D/g,'').slice(0,6))}/></label></div>;
  return <SectionCard className="crm-approval-workspace crm-fulfillment-workspace" title={labels[stage]} action={<button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={()=>{refresh();onPolicyRefresh();}}><RefreshCw size={14}/> Refresh</button>}>
    <div className="crm-approval-body">
      <ol className="crm-approval-steps" aria-label="Approval workflow">
        {['MAKER','REVIEWER','APPROVER'].map((step,index)=><li key={step} className={stage===step?'is-current':''} aria-current={stage===step?'step':undefined}><span className="crm-approval-step-number">{index+1}</span><span><strong>{['Submit request','Verify order','Final approval'][index]}</strong><small>{step}</small></span></li>)}
      </ol>
      {error&&<div role="alert" className="crm-error-banner">{error}</div>}{notice&&<div role="status" className="crm-success-banner">{notice}</div>}
      <div className="crm-fulfillment-columns">
        <section className="crm-fulfillment-panel">
          {stage==='MAKER'&&<div className="crm-fulfillment-picker">
            <h3>New order request</h3>
            <label className="crm-form-field"><span>Operation</span><select value={operation} disabled={busy} onChange={e=>{clear();setTargetPage(1);setOperation(e.target.value);}}><option value={FULFILLMENT_ACTION}>Authorize fulfillment</option><option value={CANCEL_ACTION}>Cancel unpacked COD order</option><option value={PACKED_CANCEL_ACTION}>Cancel packed COD order</option>{refundEnabled&&<><option value={REFUND_ACTION}>Cancel unpacked paid order / full test refund</option><option value={PACKED_REFUND_ACTION}>Cancel packed paid order / full test refund</option></>}</select></label>
            {operation===CANCEL_ACTION&&<p className="crm-fulfillment-hint">Only confirmed or processing COD orders without a packing record. Verify all goods are still saleable and physically available before requesting cancellation. Packed orders require separate reconciliation.</p>}
            {operation===REFUND_ACTION&&<p className="crm-fulfillment-hint">Unpacked prepaid test orders only. Final approval queues a full refund to the original payment. Cancellation and stock restoration happen only after verified gateway processing.</p>}
            {isPackedAction(operation)&&<p className="crm-fulfillment-hint">Approved packing only; no courier handover. Unpack and inspect every item, void the unused label as applicable, and record the warehouse reference. Do not request full restoration for missing or damaged goods.</p>}
            <form className="crm-fulfillment-search" onSubmit={e=>{e.preventDefault();clear();setQuery(search.trim());setTargetPage(1);setReload(v=>v+1);}}><label className="crm-form-field"><span>Search order number</span><input placeholder="Order number" maxLength={50} value={search} disabled={busy} onChange={e=>setSearch(e.target.value)}/></label><button className="crm-button crm-button-secondary" disabled={busy}>Search</button></form>
            <label className="crm-form-field"><span>Eligible allocated order *</span><select value={target?.order_id||''} disabled={busy||!targets} onChange={e=>{clear();setTarget(targets.results.find(t=>String(t.order_id)===e.target.value)||null);}}><option value="">Select order</option>{targets?.results.map(t=><option key={t.order_id} value={t.order_id}>{t.order_number} · ₹{t.amount}</option>)}</select></label>
            {targets&&!targets.results.length&&<p className="crm-fulfillment-hint">No eligible orders found.</p>}
            <Pager page={targetPage} data={targets} busy={busy||!targets} change={p=>{clear();setTargetPage(p);}}/>
          </div>}
          <div className="crm-fulfillment-panel-heading"><h3>{stage==='MAKER'?'My requests':'Awaiting your decision'}</h3>{queue&&<span>{queue.count} requests</span>}</div>
          {!queue?<p role="status" className="crm-fulfillment-hint">Loading requests or unavailable.</p>:!queue.results.length?<EmptyState title="No requests" message="Refresh to check for requests."/>:<div className="crm-table-wrap crm-approval-table-wrap" tabIndex={0} aria-label="Fulfillment requests"><table className="crm-table crm-fulfillment-queue"><thead><tr><th>Order / request</th><th>Status</th><th>Action</th></tr></thead><tbody>{queue.results.map(row=><tr key={row.id} className={selected?.id===row.id?'is-selected':''}><td><strong>{row.payload.order_number}</strong><small>#{row.id} · {isRefundAction(row.action)?"Test refund":isCancellationAction(row.action)?"Cancellation":"Fulfillment"} · {row.payload.payment}</small></td><td><StatusBadge status={isRefundAction(row.action)&&row.status==='APPLIED'?'Refund authorized':row.status.replaceAll('_',' ')}/></td><td><button type="button" className="crm-button crm-button-secondary" aria-pressed={selected?.id===row.id} disabled={busy} onClick={()=>{clear();setSelected(row);}}>Inspect</button></td></tr>)}</tbody></table></div>}
          {queue&&<Pager page={page} data={queue} busy={busy} change={p=>{clear();setPage(p);}}/>}
        </section>
        <section className="crm-fulfillment-panel crm-fulfillment-detail" aria-label="Selected fulfillment request">
          {!target&&!selected&&<EmptyState title="Select an order or request" message={stage==='MAKER'?'Choose an eligible order to prepare a request.':'Inspect a request from the queue to review the evidence and make a decision.'}/>}
          {target&&stage==='MAKER'&&<form className="crm-approval-form" onSubmit={submit}><h3>{isRefundAction(target.action)?"Prepare refund":isCancellationAction(target.action)?"Prepare cancellation":"Prepare fulfillment"}</h3><Evidence data={target} onInspect={onInspect}/>{isPackedAction(target.action)&&<div className="crm-fulfillment-proof"><label className="crm-form-field"><span>Warehouse reconciliation reference *</span><input required minLength={3} maxLength={120} value={warehouseReference} disabled={busy} onChange={e=>setWarehouseReference(e.target.value)}/></label><label><input type="checkbox" required checked={saleable} disabled={busy} onChange={e=>setSaleable(e.target.checked)}/> All allocated goods unpacked, inspected, saleable and physically in warehouse; no courier handover.</label></div>}{proof}<div className="crm-approval-actions"><button className="crm-button crm-button-primary" disabled={busy||!warehouseReady||!note.trim()||otp.length!==6}>{busy?'Submitting…':'Submit for review'}</button></div></form>}
          {selected&&<form className="crm-approval-form" onSubmit={submit}>
            <div className="crm-fulfillment-panel-heading"><h3>Request #{selected.id}</h3><StatusBadge status={isRefundAction(selected.action)&&selected.status==='APPLIED'?'Refund authorized':selected.status.replaceAll('_',' ')}/></div>
            <Evidence data={selected.payload} onInspect={onInspect}/>
            <div className="crm-approval-evidence crm-fulfillment-history"><p><strong>Maker #{selected.maker_id}</strong> {selected.maker_reason}</p>{selected.reviewer_id&&<p><strong>Reviewer #{selected.reviewer_id}</strong> {selected.review_note}</p>}{selected.approver_id&&<p><strong>Approver #{selected.approver_id}</strong> {selected.approval_note}</p>}<p>Expires {new Date(selected.expires_at).toLocaleString()}</p></div>
            {allowed.length>0&&<><label className="crm-form-field"><span>Decision *</span><select required value={decision} disabled={busy} onChange={e=>setDecision(e.target.value)}><option value="">Choose decision</option>{allowed.map(d=><option key={d} value={d}>{decisionLabel(d,selected.payload)}</option>)}</select></label>{proof}{isPackedAction(selected.action)&&<p className="crm-fulfillment-hint">Independently check the warehouse reference and every allocated item before approving. Keep goods segregated until final cancellation or verified refund.</p>}<p className="crm-fulfillment-hint"><ShieldCheck size={15}/> {stage==='APPROVER'?(isRefundAction(selected.action)?'Final approval authorizes the refund worker; it does not confirm a refund or release stock. Verify goods are saleable.':isCancellationAction(selected.action)?'Final approval cancels this COD order and restores allocated stock and coupon usage. Confirm physical stock is saleable before approving.':'Final approval moves this order to Processing.'):'Verification forwards the request to an independent approver.'}</p></>}
            <div className="crm-approval-actions"><button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={clear}>Close</button>{allowed.length>0&&<button type="submit" className={`crm-button crm-button-primary${decision==='reject'?' crm-approval-reject':''}`} disabled={busy||!allowed.includes(decision)||!note.trim()||otp.length!==6}>{busy?'Submitting…':decisionLabel(decision,selected.payload)}</button>}</div>
          </form>}
        </section>
      </div>
    </div>
  </SectionCard>;
}
