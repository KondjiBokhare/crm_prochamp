import { useMemo, useRef, useState } from 'react';
import { SectionCard, EmptyState, StatusBadge } from './CrmUI';
import { useApprovalResource } from '../../hooks/useApprovalResource.js';
import { createWriteRequestIdentity } from '../../services/writeRequestIdentity.js';
import { communicationQueue, communicationDecisions, decideCommunication } from '../../services/communicationApproval.js';
import { textProblem, validOtp } from '../../services/communicationValidation.js';

function DecisionForm({row, stage, request, onDone}) {
  const [note,setNote]=useState(''),[otp,setOtp]=useState(''),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const identity=useRef(null), inFlight=useRef(false);
  if(identity.current===null) identity.current=createWriteRequestIdentity();
  const decisions=communicationDecisions(stage,row.status);
  const invalid=textProblem(note,'Decision evidence',10,500,true) || (!validOtp(otp) && 'Enter a fresh 6-digit authenticator code.');
  async function decide(decision){
    if(inFlight.current || invalid || !decisions.includes(decision)) return;
    inFlight.current=true; setBusy(true); setError('');
    try {
      const key=identity.current.keyFor('decision',[row.id,decision,note.trim()]);
      const result=await decideCommunication(request,row,stage,decision,note,otp,key);
      identity.current.clear(); onDone(result);
    }catch(e){setError(e.message||'Decision failed.');}
    finally{setOtp('');setBusy(false);inFlight.current=false;}
  }
  if(!decisions.length)return null;
  return <div className="communication-decision-form">
    <label className="crm-form-field"><span>Decision evidence *</span><textarea rows={3} maxLength={500} value={note} disabled={busy} onChange={e=>setNote(e.target.value)}/></label>
    <label className="crm-form-field"><span>Fresh authenticator code *</span><input type="password" inputMode="numeric" autoComplete="off" maxLength={6} value={otp} disabled={busy} onChange={e=>setOtp(e.target.value.replace(/[^0-9]/g,'').slice(0,6))}/></label>
    {error&&<p role="alert" className="crm-error-banner">{error}</p>}
    {invalid&&<p className="communication-validation">{invalid}</p>}
    <div className="crm-form-actions">{decisions.map(d=><button type="button" key={d} disabled={busy||Boolean(invalid)} className={`crm-button ${d==='reject'?'crm-button-danger':'crm-button-primary'}`} onClick={()=>decide(d)}>{d==='verify'?'Verify and forward':d==='approve'?'Authorize publication':'Reject proposal'}</button>)}</div>
  </div>;
}

export default function CommunicationApprovalQueue({request,stage,scope,revision,onApplied}) {
  const [page,setPage]=useState(1),[refresh,setRefresh]=useState(0),[selected,setSelected]=useState(null),[notice,setNotice]=useState('');
  const key=useMemo(()=>({enabled:Boolean(stage),args:[request,page],scope:[scope,stage,revision,refresh]}),[request,page,scope,stage,revision,refresh]);
  const {data,error}=useApprovalResource(communicationQueue,key,undefined,'Could not load communication approvals.');
  const rows=data?.results||[],row=rows.find(r=>r.id===selected), details=row?.payload?.details;
  function reload(){setSelected(null);setRefresh(v=>v+1);}
  return <div className="communication-approval-workspace">
    <SectionCard title={stage==='MAKER'?'My proposals':stage==='REVIEWER'?'Review queue':'Final approval queue'} action={<button type="button" className="crm-button crm-button-secondary" onClick={()=>{setNotice('');reload();}}>Refresh</button>}>
      <div className="communication-approval-body">
      {notice&&<p role="status" className="crm-success-banner">{notice}</p>}
      {error&&<p role="alert" className="crm-error-banner">{error}</p>}
      {!data&&!error&&<p>Loading proposals…</p>}
      {data&&!rows.length&&<EmptyState title="No proposals" message="No requests are available on this page."/>}
      {rows.map(item=><button key={item.id} type="button" aria-pressed={selected===item.id} onClick={()=>setSelected(item.id)} className="communication-proposal-row"><strong>#{item.id} · {item.payload?.details?.subject}</strong><span>{item.payload?.audience_label} · {item.payload?.recipient_count} recipients</span><StatusBadge status={item.status}/></button>)}
      {(page>1||data?.next)&&<div className="crm-form-actions"><button className="crm-button crm-button-secondary" disabled={page<=1} onClick={()=>{setSelected(null);setPage(p=>p-1);}}>Previous</button><span>Page {page}</span><button className="crm-button crm-button-secondary" disabled={!data?.next} onClick={()=>{setSelected(null);setPage(p=>p+1);}}>Next</button></div>}
      </div>
    </SectionCard>
    <SectionCard title="Publication evidence">
      <div className="communication-approval-body">
      {!row||!details?<EmptyState title="Select a proposal" message="Inspect the exact message and audience before deciding."/>:<>
        <StatusBadge status={row.status}/><h3>{details.subject}</h3><p className="communication-message-preview">{details.body}</p>
        <dl className="communication-evidence"><dt>Channel</dt><dd>{details.channel}</dd><dt>Audience</dt><dd>{row.payload.audience_label}</dd><dt>Recipients</dt><dd>{row.payload.recipient_count}</dd><dt>Message type</dt><dd>{details.type}</dd><dt>Destination</dt><dd>{details.link||'None'}</dd><dt>Template ID</dt><dd>{details.templateId||'None'}</dd><dt>Schedule</dt><dd>{details.scheduledAt||'Immediate after approval'}</dd><dt>Delivery</dt><dd>{details.scheduledAt?'Schedule record only':details.channel==='In-app'?'In-app publication':'Record only; no external delivery'}</dd><dt>Maker</dt><dd>#{row.maker_id} · {row.maker_reason}</dd><dt>Reviewer</dt><dd>{row.reviewer_id?`#${row.reviewer_id} · ${row.review_note}`:'Pending'}</dd><dt>Final decision</dt><dd>{row.approval_note||'Not recorded'}</dd><dt>Expires</dt><dd>{new Date(row.expires_at).toLocaleString()}</dd></dl>
        <DecisionForm key={`${row.id}:${row.status}:${stage}:${refresh}`} row={row} stage={stage} request={request} onDone={result=>{setNotice(`Proposal #${result.id}: ${result.status}.`);reload();onApplied?.();}}/>
      </>}
      </div>
    </SectionCard>
  </div>;
}
