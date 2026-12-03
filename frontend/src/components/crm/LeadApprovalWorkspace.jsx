import { useMemo, useRef, useState } from 'react';
import { SectionCard, StatusBadge } from './CrmUI';
import { useApprovalResource } from '../../hooks/useApprovalResource';
import { useCurrentTime } from '../../hooks/useCurrentTime';
import { hasApprovalDeadlinePassed, isApprovalExpired } from '../../services/approvalExpiry';
import { createWriteRequestIdentity } from '../../services/writeRequestIdentity';
import { LEAD_ACTIONS, LEAD_EMPTY, LEAD_SOURCES, LEAD_STATUSES, leadQueue, leadTargets, leadStaff, leadPayload, leadDecisions, submitLead, decideLead } from '../../services/leadApproval';
import '../../styles/return-management.css';

const EMPTY = {...LEAD_EMPTY,staff_id:'',type:'Call',summary:''};
function Pager({page,setPage,data,busy}) {return <div className="return-pager"><button type="button" disabled={busy||page===1} onClick={()=>setPage(page-1)}>Previous</button><span>Page {page}</span><button type="button" disabled={busy||!data?.next} onClick={()=>setPage(page+1)}>Next</button></div>;}
function DetailsFields({form,field,busy,create}) {
  return <div className="crm-form-grid">{[['name','Name',120],['email','Email',180],['phone','Phone',32],['company','Company',120],['city','City',80]].map(([key,label,max])=><label className="crm-form-field" key={key}>{label}<input required={key==='name'||key==='email'} type={key==='email'?'email':'text'} maxLength={max} disabled={busy} value={form[key]} onChange={e=>field(key,e.target.value)}/></label>)}
    <label className="crm-form-field">Source<select disabled={busy} value={form.source} onChange={e=>field('source',e.target.value)}>{LEAD_SOURCES.map(v=><option key={v}>{v}</option>)}</select></label>
    <label className="crm-form-field">Status<select disabled={busy||create} value={form.status} onChange={e=>field('status',e.target.value)}>{LEAD_STATUSES.map(v=><option key={v}>{v}</option>)}</select></label>
    <label className="crm-form-field">Score<input type="number" min={0} max={100} required disabled={busy} value={form.score} onChange={e=>field('score',e.target.value)}/></label>
    <label className="crm-form-field">Estimated value (INR)<input type="number" min={0} max="9999999999.99" step="0.01" required disabled={busy} value={form.estimated_value} onChange={e=>field('estimated_value',e.target.value)}/></label>
    <label className="crm-form-field">Next follow-up<input type="date" disabled={busy} value={form.next_follow_up_at||''} onChange={e=>field('next_follow_up_at',e.target.value)}/></label>
    <label className="crm-form-field">Notes<textarea maxLength={2000} rows={3} disabled={busy} value={form.notes} onChange={e=>field('notes',e.target.value)}/></label>
  </div>;
}
function Evidence({row}) {
  const p=row.payload, d=p.details||p.before?.details;
  return <div className="return-evidence"><h3>{LEAD_ACTIONS[row.action]}</h3><dl>{d&&Object.entries(d).map(([key,value])=><div key={key}><dt>{key.replaceAll('_',' ')}</dt><dd>{String(value??'—')}</dd></div>)}{p.before&&<><div><dt>Lead</dt><dd>{p.before.code}</dd></div><div><dt>Previous owner</dt><dd>{p.before.assigned_to}</dd></div></>}{p.assignment&&<div><dt>Proposed owner</dt><dd>{p.assignment.email}</dd></div>}{row.action==='LOG_FOLLOWUP'&&<div><dt>Follow-up</dt><dd>{p.submitted.type}: {p.submitted.summary} · {p.submitted.next_follow_up_at||'No next date'}</dd></div>}{p.conversion&&<div><dt>Customer conversion</dt><dd>{p.conversion.customer_id?`Link customer #${p.conversion.customer_id}`:'Create new CRM customer record'}</dd></div>}</dl>{row.action==='UPDATE_LEAD'&&p.before&&<details><summary>Previous details</summary><dl>{Object.entries(p.before.details).map(([key,value])=><div key={key}><dt>{key.replaceAll('_',' ')}</dt><dd>{String(value??'—')}</dd></div>)}</dl></details>}<p>Maker: {row.maker_reason}</p>{row.review_note&&<p>Reviewer: {row.review_note}</p>}<StatusBadge status={row.status.replaceAll('_',' ')}/><small>Expires {new Date(row.expires_at).toLocaleString()}</small></div>;
}
export default function LeadApprovalWorkspace({stage,request,onApplied}) {
  const now=useCurrentTime();
  const [page,setPage]=useState(1),[targetPage,setTargetPage]=useState(1),[staffPage,setStaffPage]=useState(1),[reload,setReload]=useState(0);
  const [search,setSearch]=useState(''),[selected,setSelected]=useState(null),[target,setTarget]=useState(null),[action,setAction]=useState('CREATE_LEAD'),[form,setForm]=useState(EMPTY);
  const [note,setNote]=useState(''),[otp,setOtp]=useState(''),[decision,setDecision]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState(''),[notice,setNotice]=useState('');
  const identity=useRef(null),inFlight=useRef(false);
  if(identity.current===null)identity.current=createWriteRequestIdentity();
  const proposing=stage==='MAKER'&&!selected, needsTarget=proposing&&action!=='CREATE_LEAD';
  const key=useMemo(()=>({enabled:true,args:[request,page],scope:[stage,request,page,reload]}),[stage,request,page,reload]);
  const targetKey=useMemo(()=>({enabled:needsTarget,args:[request,targetPage,search],scope:[request,reload,needsTarget,targetPage,search]}),[request,reload,needsTarget,targetPage,search]);
  const staffKey=useMemo(()=>({enabled:needsTarget&&action==='ASSIGN_LEAD',args:[request,staffPage],scope:[request,reload,needsTarget,action,staffPage]}),[request,reload,needsTarget,action,staffPage]);
  const {data:queue,error:loadError}=useApprovalResource(leadQueue,key,undefined,'Could not load lead proposals.');
  const {data:targets,error:targetError}=useApprovalResource(leadTargets,targetKey,undefined,'Could not load leads.');
  const {data:staff,error:staffError}=useApprovalResource(leadStaff,staffKey,undefined,'Could not load eligible staff.');
  const allowed=selected&&!isApprovalExpired(selected.expires_at,now)?leadDecisions(stage,selected.status):[];
  function field(name,value){setForm(old=>({...old,[name]:value}));}
  function clear(row=null){setSelected(row);setTarget(null);setForm(EMPTY);setAction('CREATE_LEAD');setNote('');setOtp('');setDecision('');setError('');}
  function refresh(){clear();setReload(v=>v+1);}
  async function submit(event){
    event.preventDefault();
    if(inFlight.current||!/^\d{6}$/.test(otp)||note.trim().length<(proposing?10:1)||(!proposing&&(hasApprovalDeadlinePassed(selected?.expires_at)||!allowed.includes(decision))))return;
    inFlight.current=true;setBusy(true);setError('');setNotice('');
    try{const payload=proposing?leadPayload(action,form,target):null;
      const requestId=identity.current.keyFor(stage,proposing?[action,payload,note.trim()]:[selected.id,decision,note.trim()]);
      const row=proposing?await submitLead(request,action,payload,note,otp,requestId):await decideLead(request,selected,stage,decision,note,otp,requestId);
      identity.current.clear();clear();setNotice(`Request #${row.id}: ${row.status.replaceAll('_',' ')}`);setReload(v=>v+1);onApplied?.();
    }catch(err){setError(err.message||'Lead approval failed.');}finally{setOtp('');setBusy(false);inFlight.current=false;}
  }
  return <div className="return-management"><div className="return-tabs"><strong>Lead approvals · {stage}</strong><button type="button" disabled={busy} onClick={refresh}>Refresh</button></div>
    {(error||loadError||targetError||staffError)&&<div className="crm-error-banner" role="alert">{error||loadError||targetError||staffError}</div>}{notice&&<div className="crm-success-banner" role="status">{notice}</div>}
    <div className="return-columns"><SectionCard title={stage==='MAKER'?'My proposals':'Awaiting your decision'}>{stage==='MAKER'&&<button type="button" className="crm-button crm-button-primary" disabled={busy} onClick={()=>clear()}>New lead proposal</button>}<div className="return-stack">{queue?.results.map(row=><button type="button" className="return-queue-item" key={row.id} disabled={busy} aria-pressed={selected?.id===row.id} onClick={()=>clear(row)}><strong>#{row.id} · {LEAD_ACTIONS[row.action]}</strong><span>{row.payload.details?.name||row.payload.before?.code} · {row.status.replaceAll('_',' ')}</span></button>)}{!queue?.results.length&&<p>{loadError?'Queue unavailable.':queue?'No proposals.':'Loading queue…'}</p>}</div><Pager page={page} setPage={v=>{clear();setPage(v)}} data={queue} busy={busy}/></SectionCard>
    <SectionCard title={proposing?'Prepare lead proposal':'Proposal evidence'}>{!proposing&&!selected?<p>Select a request to review.</p>:<form className="return-stack" onSubmit={submit}>
    {proposing&&<><label className="crm-form-field">Action<select disabled={busy} value={action} onChange={e=>{setAction(e.target.value);setTarget(null);setForm(EMPTY);setTargetPage(1);setStaffPage(1);}}>{Object.entries(LEAD_ACTIONS).map(([v,label])=><option value={v} key={v}>{label}</option>)}</select></label>
    {needsTarget&&<><label className="crm-form-field">Find lead<input disabled={busy} value={search} onChange={e=>{setSearch(e.target.value);setTargetPage(1);setTarget(null);setForm(EMPTY);}} placeholder="Name, email or lead code"/></label><label className="crm-form-field">Select lead<select required disabled={busy||!targets} value={target?.lead_id||''} onChange={e=>{const t=targets.results.find(v=>String(v.lead_id)===e.target.value)||null;setTarget(t);setForm({...EMPTY,...(action==='UPDATE_LEAD'?t?.details:{}),next_follow_up_at:action==='UPDATE_LEAD'?t?.details?.next_follow_up_at||'':''});}}><option value="">Choose lead</option>{targets?.results.map(t=><option key={t.lead_id} value={t.lead_id}>{t.code} · {t.details.name} · {t.details.status}</option>)}</select></label><Pager page={targetPage} setPage={v=>{setTarget(null);setForm(EMPTY);setTargetPage(v)}} data={targets} busy={busy}/></>}
    {(action==='CREATE_LEAD'||(action==='UPDATE_LEAD'&&target))&&<DetailsFields form={form} field={field} busy={busy} create={action==='CREATE_LEAD'}/>}
    {action==='ASSIGN_LEAD'&&target&&<><label className="crm-form-field">Owner<select disabled={busy||!staff} value={form.staff_id} onChange={e=>field('staff_id',e.target.value)}><option value="">Choose owner</option><option value="unassigned">Unassigned</option>{staff?.results.map(u=><option key={u.id} value={u.id}>{u.email}</option>)}</select></label><Pager page={staffPage} setPage={v=>{field('staff_id','');setStaffPage(v)}} data={staff} busy={busy}/></>}
    {action==='LOG_FOLLOWUP'&&target&&<><label className="crm-form-field">Type<select disabled={busy} value={form.type} onChange={e=>field('type',e.target.value)}>{['Call','Email','Meeting','Note'].map(v=><option key={v}>{v}</option>)}</select></label><label className="crm-form-field">Summary<textarea required maxLength={1000} rows={3} disabled={busy} value={form.summary} onChange={e=>field('summary',e.target.value)}/></label><label className="crm-form-field">Next follow-up<input type="date" disabled={busy} value={form.next_follow_up_at} onChange={e=>field('next_follow_up_at',e.target.value)}/></label></>}
    {action==='CONVERT_LEAD'&&target&&<p>Only qualified or proposal-stage leads can convert. Final approval links a matching active customer or creates a CRM customer record, not a login account.</p>}</>}
    {selected&&<Evidence row={selected}/>}{allowed.length>0&&<label className="crm-form-field">Decision<select required disabled={busy} value={decision} onChange={e=>setDecision(e.target.value)}><option value="">Choose</option>{allowed.map(v=><option key={v}>{v}</option>)}</select></label>}
    {(proposing||allowed.length>0)&&<><label className="crm-form-field">Reason / verification evidence<textarea required minLength={proposing?10:1} maxLength={500} rows={3} disabled={busy} value={note} onChange={e=>setNote(e.target.value)}/></label><label className="crm-form-field">Fresh authenticator code<input required type="password" inputMode="numeric" autoComplete="one-time-code" maxLength={6} disabled={busy} value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,''))}/></label><button type="submit" className="crm-button crm-button-primary" disabled={busy||otp.length!==6||note.trim().length<(proposing?10:1)||(proposing&&needsTarget&&!target)||(proposing&&action==='ASSIGN_LEAD'&&(!staff||!form.staff_id))||(!proposing&&!allowed.includes(decision))}>{busy?'Submitting…':proposing?'Submit for review':'Submit decision'}</button></>}
    </form>}</SectionCard></div></div>;
}
