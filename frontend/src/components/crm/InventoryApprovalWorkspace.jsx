import { useApprovalResource } from "../../hooks/useApprovalResource";
import { isApprovalExpired } from "../../services/approvalExpiry";
import { useCurrentTime } from "../../hooks/useCurrentTime";
import {useMemo, useRef,useState} from 'react';
import {RefreshCw} from 'lucide-react';
import {SectionCard,EmptyState,StatusBadge} from './CrmUI';
import {createWriteRequestIdentity} from '../../services/writeRequestIdentity';
import {listInventoryTargets,listInventoryApprovals,stockProposal,submitInventoryProposal,inventoryDecisions,decideInventoryProposal,movementDirections} from '../../services/inventoryApprovalService';
import '../../styles/category-approval.css';
import '../../styles/inventory-approval.css';

const label={MAKER:'Maker · My proposals',REVIEWER:'Reviewer · Verification queue',APPROVER:'Approver · Final approval queue'};
const types={RESTOCK:'Restock',DAMAGE:'Damage / write-off',COUNT_CORRECTION:'Physical count correction',ADJUSTMENT:'Manual adjustment'};
const directions={ADD:'Add quantity',REMOVE:'Remove quantity',SET:'Set exact count'};
const decisions={verify:'Verify and forward',approve:'Approve and apply',reject:'Reject'};
const date=value=>value ? new Date(value).toLocaleString() : '—';
const expired=(row, now) =>['PENDING_REVIEW','PENDING_APPROVAL'].includes(row.status)&&isApprovalExpired(row.expires_at, now);
const emptyForm=()=>({movementType:'RESTOCK',direction:'ADD',quantity:'1'});
function Comparison({before,after,delta}){return <div className="crm-inventory-comparison">{[['Current stock',before],['Proposed stock',after],['Change',delta>0?`+${delta}`:delta]].map(([title,value])=><div key={title}><small>{title}</small><strong>{value}</strong></div>)}</div>;}
function Pager({page,data,busy,onChange}){return <div className="crm-approval-pagination"><button type="button" className="crm-button crm-button-secondary" disabled={busy||page===1} onClick={()=>onChange(page-1)}>Previous</button><span>Page {page} · {data?.count||0} records</span><button type="button" className="crm-button crm-button-secondary" disabled={busy||!data?.next} onClick={()=>onChange(page+1)}>Next</button></div>;}
export default function InventoryApprovalWorkspace({stage,request,onApplied,onPolicyRefresh}){
  const now = useCurrentTime();
  const [search,setSearch]=useState(''),[query,setQuery]=useState(''),[targetPage,setTargetPage]=useState(1),[target,setTarget]=useState(null);
  const [form,setForm]=useState(emptyForm),[page,setPage]=useState(1),[reload,setReload]=useState(0),[selected,setSelected]=useState(null),[decision,setDecision]=useState('');
  const [note,setNote]=useState(''),[otp,setOtp]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const inFlight=useRef(false),identity=useRef(null);
  if (identity.current === null) { identity.current=createWriteRequestIdentity(); }
  const queueRequestKey = useMemo(() => ({ args: [request,page], scope: [request,page,reload,stage], enabled: true }), [request,page,reload,stage]);
  const { data: queue } = useApprovalResource(listInventoryApprovals, queueRequestKey, setError, 'Queue unavailable.');
  const targetsRequestKey = useMemo(() => ({ args: [request,query,targetPage], scope: [request,stage,query,targetPage,reload], enabled: stage === 'MAKER' }), [request,stage,query,targetPage,reload]);
  const { data: targets } = useApprovalResource(listInventoryTargets, targetsRequestKey, setError, 'Products unavailable.');
  let preview=null;try{if(target)preview=stockProposal(target,form);}catch{/* show validation on submission */}
  function clearDecision(){setSelected(null);setDecision('');setNote('');setOtp('');}
  function refresh(){setTarget(null);clearDecision();setPage(1);setReload(v=>v+1);}
  function targetSearch(e){e.preventDefault();setTarget(null);setOtp('');setQuery(search.trim());setTargetPage(1);setReload(v=>v+1);}
  function choose(row){setSelected(row);setDecision('');setNote('');setOtp('');}
  async function submit(e){
    e.preventDefault();if(inFlight.current||!note.trim()||!/^\d{6}$/.test(otp))return;
    if(stage!=='MAKER'&&(!selected||expired(selected, Date.now())||!inventoryDecisions(stage,selected.status).includes(decision)))return;
    inFlight.current=true;setBusy(true);setError('');setNotice('');
    try{
      const payload=stage==='MAKER'?stockProposal(target,form).payload:null;
      const key=identity.current.keyFor(stage,stage==='MAKER'?[payload,note.trim()]:[selected.id,decision,note.trim()]);
      const result=stage==='MAKER'?await submitInventoryProposal(request,payload,note,otp,key):await decideInventoryProposal(request,selected,stage,decision,note,otp,key);
      identity.current.clear();setNotice(`Request #${result.id}: ${result.status.replaceAll('_',' ')}`);if(result.status==='APPLIED')onApplied();if(stage==='MAKER')setForm(emptyForm());refresh();
    }catch(err){
      const uncertain=err.status===0||err.status>=500||err.payload?.code==='write_contention';
      setError(uncertain?'Outcome uncertain. Check the queue or retry the unchanged request with a fresh OTP.':err.message||'Request failed.');
      if(!uncertain&&(err.status===404||err.status===409||(err.status===403&&!String(err.payload?.code||'').startsWith('step_up')))){refresh();onPolicyRefresh();}
    }finally{setOtp('');inFlight.current=false;setBusy(false);}
  }
  const proof=<><label className="crm-form-field"><span>{stage==='MAKER'?'Reason / reference':'Decision note'} *</span><textarea required maxLength={500} rows={3} value={note} disabled={busy} onChange={e=>setNote(e.target.value)}/></label><label className="crm-form-field"><span>Fresh authenticator code *</span><input type="password" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required maxLength={6} value={otp} disabled={busy} onChange={e=>setOtp(e.target.value.replace(/\D/g,'').slice(0,6))}/></label></>;
  return <SectionCard className="crm-approval-workspace crm-inventory-approval" title="Stock adjustments" subtitle={label[stage]} action={<button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={()=>{setError('');refresh();onPolicyRefresh();}}><RefreshCw size={14}/> Refresh</button>}><div className="crm-approval-body">
    {error&&<div role="alert" className="crm-error-banner">{error}</div>}{notice&&<div role="status" className="crm-success-banner">{notice}</div>}
    {stage==='MAKER'&&<><form className="crm-inventory-search" onSubmit={targetSearch}><label className="crm-form-field"><span>Find product</span><input maxLength={120} value={search} disabled={busy} onChange={e=>setSearch(e.target.value)} placeholder="Name or SKU"/></label><button type="submit" className="crm-button crm-button-secondary" disabled={busy}>Search</button></form>
      <label className="crm-form-field"><span>Product *</span><select value={target?.id||''} disabled={busy||!targets} onChange={e=>{setTarget(targets.results.find(p=>String(p.id)===e.target.value)||null);setOtp('');}}><option value="">Select product</option>{targets?.results.map(p=><option key={p.id} value={p.id}>{p.name} · {p.sku} · Stock {p.stock}</option>)}</select></label>
      {!targets?<p role="status">Loading products or unavailable.</p>:!targets.results.length&&<EmptyState title="No eligible products" message="Try a different name or SKU."/>}<Pager page={targetPage} data={targets} busy={busy||!targets} onChange={p=>{setTarget(null);setOtp('');setTargetPage(p);}}/>
      <form className="crm-approval-form" onSubmit={submit}><div className="crm-approval-panel-heading"><h3>Prepare stock change</h3></div><div className="crm-inventory-fields"><label className="crm-form-field"><span>Movement type</span><select disabled={busy} value={form.movementType} onChange={e=>{const type=e.target.value;setForm(f=>({...f,movementType:type,direction:movementDirections[type][0]}));}}>{Object.entries(types).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select></label><label className="crm-form-field"><span>Direction</span><select disabled={busy} value={form.direction} onChange={e=>setForm(f=>({...f,direction:e.target.value}))}>{movementDirections[form.movementType].map(v=><option key={v} value={v}>{directions[v]}</option>)}</select></label><label className="crm-form-field"><span>{form.direction==='SET'?'New stock count':'Quantity'} *</span><input required type="number" min={form.direction==='SET'?0:1} max={1000000} step={1} value={form.quantity} disabled={busy} onChange={e=>setForm(f=>({...f,quantity:e.target.value}))}/></label></div>
      {preview?<Comparison before={target.stock} after={preview.after} delta={preview.delta}/>:target&&<p className="crm-inventory-note">Current stock: {target.stock}. Enter a valid change of 1–10,000 units.</p>}
      {proof}<div className="crm-approval-actions"><button className="crm-button crm-button-primary" type="submit" disabled={busy||!preview||!note.trim()||otp.length!==6}>{busy?'Submitting…':'Submit for review'}</button></div></form></>}
    <div className="crm-approval-queue-heading"><h3>{stage==='MAKER'?'My requests':'Awaiting your decision'}</h3></div>
    {!queue?<p role="status">Queue loading or unavailable.</p>:!queue.results.length?<EmptyState title="No requests" message="Refresh to check for new requests."/>:<div className="crm-table-wrap crm-approval-table-wrap"><table className="crm-table crm-approval-table"><thead><tr><th>Request</th><th>Product / SKU</th><th>Change</th><th>Status</th><th>Details</th></tr></thead><tbody>{queue.results.map(row=><tr key={row.id}><td>#{row.id}</td><td><strong>{row.payload.name}</strong><br/>{row.payload.sku}</td><td>{row.payload.stock_before} → {row.payload.stock_after}</td><td><StatusBadge status={expired(row, now)?'Expired':row.status.replaceAll('_',' ')}/></td><td><button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={()=>choose(row)}>Inspect</button></td></tr>)}</tbody></table></div>}
    {queue&&<Pager page={page} data={queue} busy={busy} onChange={p=>{clearDecision();setPage(p);}}/>}
    {selected&&<form className="crm-approval-form" onSubmit={submit}><div className="crm-approval-panel-heading"><div><h3>Request #{selected.id} · {selected.payload.name}</h3><p>{selected.payload.sku} · {types[selected.payload.movement_type]} · Expires {date(selected.expires_at)}</p></div></div><Comparison before={selected.payload.stock_before} after={selected.payload.stock_after} delta={selected.payload.quantity_delta}/><div className="crm-approval-evidence"><p><strong>Maker #{selected.maker_id}</strong>{selected.maker_reason}</p>{selected.reviewer_id&&<p><strong>Reviewer #{selected.reviewer_id}</strong>{selected.review_note}</p>}{selected.approver_id&&<p><strong>Approver #{selected.approver_id}</strong>{selected.approval_note}</p>}{selected.result_id&&<p>Movement #{selected.result_id}</p>}</div>
    {stage!=='MAKER'&&!expired(selected, now)&&inventoryDecisions(stage,selected.status).length>0&&<><label className="crm-form-field"><span>Decision *</span><select required value={decision} disabled={busy} onChange={e=>setDecision(e.target.value)}><option value="">Choose decision</option>{inventoryDecisions(stage,selected.status).map(v=><option key={v} value={v}>{decisions[v]}</option>)}</select></label>{proof}</>}
    <div className="crm-approval-actions"><button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={clearDecision}>Close</button>{stage!=='MAKER'&&!expired(selected, now)&&inventoryDecisions(stage,selected.status).length>0&&<button type="submit" className={`crm-button crm-button-primary${decision==='reject'?' crm-approval-reject':''}`} disabled={busy||!decision||!note.trim()||otp.length!==6}>{busy?'Processing…':decisions[decision]||'Submit decision'}</button>}</div></form>}
  </div></SectionCard>;
}
