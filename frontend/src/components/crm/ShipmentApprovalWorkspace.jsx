import { useApprovalResource } from "../../hooks/useApprovalResource";
import { isApprovalExpired } from "../../services/approvalExpiry";
import { useCurrentTime } from "../../hooks/useCurrentTime";
import {useMemo, useRef,useState} from 'react';
import {ArrowRight, RefreshCw, ShieldCheck} from 'lucide-react';
import {SectionCard,EmptyState,StatusBadge} from './CrmUI';
import {createWriteRequestIdentity} from '../../services/writeRequestIdentity';
import {listShipmentTargets,listShipmentApprovals,shipmentPayload,submitShipment,shipmentDecisions,decideShipment,PACK,DISPATCH,DELIVER,EXCEPTION,shipmentActionLabels,selectShipmentOperation} from '../../services/shipmentApproval';
import '../../styles/category-approval.css';

const labels={MAKER:'Shipment Maker · Shipment operations',REVIEWER:'Shipment Reviewer · Verification queue',APPROVER:'Shipment Approver · Final authorization'};
const decisions={verify:'Verify and forward',approve:'Authorize operation',reject:'Reject'};
const expired=(row, now) =>isApprovalExpired(row.expires_at, now);
function Evidence({data}) {
  return <div className="crm-approval-evidence crm-fulfillment-evidence">
    <div className="crm-fulfillment-evidence-heading"><h3>{data.order_number}</h3><StatusBadge status={shipmentActionLabels[data.action]||data.action}/></div>
    <div className="crm-fulfillment-facts">
      <div><span>Payment evidence</span><strong>{data.payment}</strong><small>₹{data.amount}</small></div>
      <div><span>Stock allocation</span><strong>{data.allocation_state}</strong><small>#{data.allocation_id}</small></div>
    </div>
    <p><strong>Destination</strong> {[data.city,data.state,data.postal_code].filter(Boolean).join(', ')}</p>
    <div className="crm-table-wrap"><table className="crm-table crm-fulfillment-items"><thead><tr><th>Product / SKU</th><th>Qty</th></tr></thead><tbody>{data.items?.map(item=><tr key={item.id}><td>{item.name}<small>{item.sku}</small></td><td>{item.quantity}</td></tr>)}</tbody></table></div>
    <div className="crm-fulfillment-facts"><div><span>Fulfillment approval</span><strong>#{data.fulfillment_id}</strong></div><div><span>Packing approval</span><strong>{data.packing_approval_id?`#${data.packing_approval_id}`:'Not yet approved'}</strong></div></div>
    {data.carrier&&<p><strong>Carrier / AWB:</strong> {data.carrier} · {data.tracking_number}</p>}{data.packing_reference&&<p><strong>Packing reference:</strong> {data.packing_reference}</p>}{data.handover_reference&&<p><strong>Handover reference:</strong> {data.handover_reference}</p>}
    {data.last_packed_cancellation_id&&<p className="crm-fulfillment-hint">Prior packed cancellation #{data.last_packed_cancellation_id}: independently recheck packing, label validity and actual handover before a fresh dispatch request.</p>}
    {data.dispatch_approval_id&&<p><strong>Dispatch approval:</strong> #{data.dispatch_approval_id}</p>}{data.delivery_reference&&<p><strong>Delivery evidence reference:</strong> {data.delivery_reference}</p>}{data.cod_collection_reference&&<p><strong>COD collection evidence:</strong> {data.cod_collection_reference} · ₹{data.cod_collected_amount} (staff-attested)</p>}
    <div className="crm-fulfillment-transition"><StatusBadge status={data.shipment_before||data.before}/><ArrowRight size={15}/><StatusBadge status={data.shipment_after||data.after}/></div>
  </div>;
}
function Pager({page,data,busy,change}){return <div className="crm-approval-pagination"><button type="button" className="crm-button crm-button-secondary" disabled={busy||page<=1} onClick={()=>change(page-1)}>Previous</button><span>Page {page}</span><button type="button" className="crm-button crm-button-secondary" disabled={busy||!data?.next} onClick={()=>change(page+1)}>Next</button></div>;}
export default function ShipmentApprovalWorkspace({stage,request,onApplied,onPolicyRefresh}){
  const now = useCurrentTime();
  const [search,setSearch]=useState(''),[query,setQuery]=useState(''),[targetPage,setTargetPage]=useState(1),[target,setTarget]=useState(null);
  const [page,setPage]=useState(1),[reload,setReload]=useState(0),[selected,setSelected]=useState(null),[decision,setDecision]=useState('');
  const [note,setNote]=useState(''),[otp,setOtp]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const [form,setForm]=useState({});
  const inFlight=useRef(false),identity=useRef(null);if (identity.current === null) { identity.current=createWriteRequestIdentity(); }
  const queueRequestKey = useMemo(() => ({ args: [request,page], scope: [request,page,reload,stage], enabled: true }), [request,page,reload,stage]);
  const { data: queue } = useApprovalResource(listShipmentApprovals, queueRequestKey, setError, 'Queue unavailable.');
  const targetsRequestKey = useMemo(() => ({ args: [request,query,targetPage], scope: [request,query,targetPage,reload,stage], enabled: stage === 'MAKER' }), [request,query,targetPage,reload,stage]);
  const { data: targets } = useApprovalResource(listShipmentTargets, targetsRequestKey, setError, 'Orders unavailable.');
  function clear(){setForm({});setSelected(null);setTarget(null);setDecision('');setNote('');setOtp('');}
  function refresh(){clear();setReload(v=>v+1);setPage(1);setTargetPage(1);}
  const allowed=selected&&!expired(selected, now)?shipmentDecisions(stage,selected.status):[];
  async function submit(event){event.preventDefault();if(stage !== 'MAKER' && isApprovalExpired(selected?.expires_at, Date.now()))return;if(inFlight.current||!note.trim()||!/^\d{6}$/.test(otp)|| (stage==='MAKER'?!target:!allowed.includes(decision)))return;
    inFlight.current=true;setBusy(true);setError('');setNotice('');
    try{const key=identity.current.keyFor(stage,stage==='MAKER'?[target.action,shipmentPayload(target,form),note.trim()]:[selected.id,decision,note.trim()]);
      const result=stage==='MAKER'?await submitShipment(request,target,form,note,otp,key):await decideShipment(request,selected,stage,decision,note,otp,key);
      identity.current.clear();setNotice(`Request #${result.id}: ${result.status.replaceAll('_',' ')}`);refresh();if(result.status==='APPLIED')onApplied();
    }catch(e){const uncertain=e.status===0||e.status>=500||e.payload?.code==='write_contention';setError(uncertain?'Outcome uncertain. Check the queue or retry the unchanged request with a fresh OTP.':e.message||'Request failed.');if(!uncertain&&(e.status===409||e.status===404)){refresh();onPolicyRefresh();}}
    finally{inFlight.current=false;setBusy(false);setOtp('');}}
  const proof=<div className="crm-fulfillment-proof"><label className="crm-form-field"><span>{stage==='MAKER'?'Business reason':'Decision note'} *</span><textarea required rows={3} maxLength={500} value={note} disabled={busy} onChange={e=>setNote(e.target.value)}/></label><label className="crm-form-field"><span>Fresh authenticator code *</span><input type="password" placeholder="6-digit code" autoComplete="one-time-code" inputMode="numeric" required pattern="[0-9]{6}" maxLength={6} value={otp} disabled={busy} onChange={e=>setOtp(e.target.value.replace(/\D/g,'').slice(0,6))}/></label></div>;
  return <SectionCard className="crm-approval-workspace crm-fulfillment-workspace" title={labels[stage]} action={<button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={()=>{refresh();onPolicyRefresh();}}><RefreshCw size={14}/> Refresh</button>}>
    <div className="crm-approval-body">
      <ol className="crm-approval-steps" aria-label="Approval workflow">
        {['MAKER','REVIEWER','APPROVER'].map((step,index)=><li key={step} className={stage===step?'is-current':''} aria-current={stage===step?'step':undefined}><span className="crm-approval-step-number">{index+1}</span><span><strong>{['Submit request','Verify evidence','Final approval'][index]}</strong><small>{step}</small></span></li>)}
      </ol>
      {error&&<div role="alert" className="crm-error-banner">{error}</div>}{notice&&<div role="status" className="crm-success-banner">{notice}</div>}
      <div className="crm-fulfillment-columns">
        <section className="crm-fulfillment-panel">
          {stage==='MAKER'&&<div className="crm-fulfillment-picker">
            <h3>New shipment request</h3>
            <form className="crm-fulfillment-search" onSubmit={e=>{e.preventDefault();clear();setQuery(search.trim());setTargetPage(1);setReload(v=>v+1);}}><label className="crm-form-field"><span>Search order number</span><input placeholder="Order number" maxLength={50} value={search} disabled={busy} onChange={e=>setSearch(e.target.value)}/></label><button className="crm-button crm-button-secondary" disabled={busy}>Search</button></form>
            <label className="crm-form-field"><span>Eligible order *</span><select value={target?.order_id||''} disabled={busy||!targets} onChange={e=>{clear();setTarget(targets.results.find(t=>String(t.order_id)===e.target.value)||null);}}><option value="">Select order</option>{targets?.results.map(t=><option key={t.order_id} value={t.order_id}>{t.order_number} · {t.before==='SHIPPED'?t.shipment_before.replaceAll('_',' '):shipmentActionLabels[t.action]}</option>)}</select></label>
            {targets&&!targets.results.length&&<p className="crm-fulfillment-hint">No eligible orders found.</p>}
            <Pager page={targetPage} data={targets} busy={busy||!targets} change={p=>{clear();setTargetPage(p);}}/>
          </div>}
          <div className="crm-fulfillment-panel-heading"><h3>{stage==='MAKER'?'My requests':'Awaiting your decision'}</h3>{queue&&<span>{queue.count} requests</span>}</div>
          {!queue?<p role="status" className="crm-fulfillment-hint">Loading requests or unavailable.</p>:!queue.results.length?<EmptyState title="No requests" message="Refresh to check for requests."/>:<div className="crm-table-wrap crm-approval-table-wrap" tabIndex={0} aria-label="Shipment requests"><table className="crm-table crm-fulfillment-queue"><thead><tr><th>Order / request</th><th>Status</th><th>Action</th></tr></thead><tbody>{queue.results.map(row=><tr key={row.id} className={selected?.id===row.id?'is-selected':''}><td><strong>{row.payload.order_number}</strong><small>#{row.id} · {shipmentActionLabels[row.action]||row.action}</small></td><td><StatusBadge status={row.status.replaceAll('_',' ')}/></td><td><button type="button" className="crm-button crm-button-secondary" aria-pressed={selected?.id===row.id} disabled={busy} onClick={()=>{clear();setSelected(row);}}>Inspect</button></td></tr>)}</tbody></table></div>}
          {queue&&<Pager page={page} data={queue} busy={busy} change={p=>{clear();setPage(p);}}/>}
        </section>
        <section className="crm-fulfillment-panel crm-fulfillment-detail" aria-label="Selected shipment request">
          {!target&&!selected&&<EmptyState title="Select an order or request" message={stage==='MAKER'?'Choose an eligible order to prepare a shipment status request.':'Inspect a request from the queue to review the evidence and make a decision.'}/>}
          {target&&stage==='MAKER'&&<form className="crm-approval-form" onSubmit={submit}><h3>Prepare request</h3>{target.allowed_actions&&<label className="crm-form-field"><span>Shipment operation *</span><select value={target.action} disabled={busy} onChange={e=>{setTarget(selectShipmentOperation(target,e.target.value));setForm({});setNote('');setOtp('');}}>{target.allowed_actions.map(a=><option key={a} value={a}>{shipmentActionLabels[a]||a}</option>)}</select></label>}<Evidence data={target}/>{target.action===PACK?<><label className="crm-form-field"><span>Courier / carrier *</span><input required maxLength={100} disabled={busy} value={form.carrier||''} onChange={e=>setForm(f=>({...f,carrier:e.target.value}))}/></label><label className="crm-form-field"><span>Tracking number / AWB *</span><input required maxLength={120} disabled={busy} value={form.tracking_number||''} onChange={e=>setForm(f=>({...f,tracking_number:e.target.value}))}/></label><label className="crm-form-field"><span>Packing checklist / manifest reference *</span><input required maxLength={120} disabled={busy} value={form.packing_reference||''} onChange={e=>setForm(f=>({...f,packing_reference:e.target.value}))}/></label><p className="crm-fulfillment-hint">Submit only after all items are physically packed and the tracking number is obtained.</p></>:target.action===DISPATCH?<><label className="crm-form-field"><span>Courier handover receipt / manifest reference *</span><input required maxLength={120} disabled={busy} value={form.handover_reference||''} onChange={e=>setForm(f=>({...f,handover_reference:e.target.value}))}/></label><p className="crm-fulfillment-hint">Submit only after actual courier handover. Final approval marks the order shipped.</p></>:<><label className="crm-form-field"><span>{target.action===DELIVER?'Proof of delivery reference':target.action===EXCEPTION?'Failed delivery / exception reference':'Courier delivery run reference'} *</span><input required maxLength={120} disabled={busy} value={form.delivery_reference||''} onChange={e=>setForm(f=>({...f,delivery_reference:e.target.value}))}/></label>{target.action===DELIVER&&target.cod_collection_required&&<><label className="crm-form-field"><span>COD amount collected (₹) *</span><input required inputMode="decimal" maxLength={13} disabled={busy} value={form.cod_collected_amount||''} onChange={e=>setForm(f=>({...f,cod_collected_amount:e.target.value}))}/></label><label className="crm-form-field"><span>Order-specific COD collection receipt *</span><input required maxLength={120} disabled={busy} value={form.cod_collection_reference||''} onChange={e=>setForm(f=>({...f,cod_collection_reference:e.target.value}))}/></label></>}<p className="crm-fulfillment-hint">Verify actual carrier evidence before submission. COD receipts are staff-attested, not bank reconciliation. An exception does not cancel the order or restore stock.</p></>}{proof}<div className="crm-approval-actions"><button className="crm-button crm-button-primary" disabled={busy||!note.trim()||otp.length!==6}>{busy?'Submitting…':'Submit for review'}</button></div></form>}
          {selected&&<form className="crm-approval-form" onSubmit={submit}>
            <div className="crm-fulfillment-panel-heading"><h3>Request #{selected.id}</h3><StatusBadge status={selected.status.replaceAll('_',' ')}/></div>
            <Evidence data={selected.payload}/>
            <div className="crm-approval-evidence crm-fulfillment-history"><p><strong>Maker #{selected.maker_id}</strong> {selected.maker_reason}</p>{selected.reviewer_id&&<p><strong>Reviewer #{selected.reviewer_id}</strong> {selected.review_note}</p>}{selected.approver_id&&<p><strong>Approver #{selected.approver_id}</strong> {selected.approval_note}</p>}<p>Expires {new Date(selected.expires_at).toLocaleString()}</p></div>
            {allowed.length>0&&<><label className="crm-form-field"><span>Decision *</span><select required value={decision} disabled={busy} onChange={e=>setDecision(e.target.value)}><option value="">Choose decision</option>{allowed.map(d=><option key={d} value={d}>{decisions[d]}</option>)}</select></label>{proof}<p className="crm-fulfillment-hint"><ShieldCheck size={15}/> {stage==='APPROVER'?'Final approval records the authorized shipment operation. No courier booking or bank verification is performed.':'Verification forwards the request to an independent approver.'}</p></>}
            <div className="crm-approval-actions"><button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={clear}>Close</button>{allowed.length>0&&<button type="submit" className={`crm-button crm-button-primary${decision==='reject'?' crm-approval-reject':''}`} disabled={busy||!allowed.includes(decision)||!note.trim()||otp.length!==6}>{busy?'Submitting…':decisions[decision]||'Submit decision'}</button>}</div>
          </form>}
        </section>
      </div>
    </div>
  </SectionCard>;
}
