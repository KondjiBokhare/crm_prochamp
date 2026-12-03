import { useMemo, useRef, useState } from 'react';
import { SectionCard, StatusBadge } from './CrmUI';
import { useApprovalResource } from '../../hooks/useApprovalResource';
import { useCurrentTime } from '../../hooks/useCurrentTime';
import { hasApprovalDeadlinePassed, isApprovalExpired } from '../../services/approvalExpiry';
import { createWriteRequestIdentity } from '../../services/writeRequestIdentity';
import { SEGMENT_RULES, segmentQueue, segmentPayload, segmentDecisions, submitSegment, decideSegment } from '../../services/segmentApproval';
import '../../styles/return-management.css';

const EMPTY = {name:'', description:'', rule:'all', status:'Active'};
export default function SegmentApprovalWorkspace({stage, request, onApplied}) {
  const now = useCurrentTime();
  const [page,setPage] = useState(1), [reload,setReload] = useState(0);
  const [selected,setSelected] = useState(null), [form,setForm] = useState(EMPTY);
  const [note,setNote] = useState(''), [otp,setOtp] = useState(''), [decision,setDecision] = useState('');
  const [busy,setBusy] = useState(false), [error,setError] = useState(''), [notice,setNotice] = useState('');
  const identity = useRef(null), inFlight = useRef(false);
  if (identity.current === null) identity.current = createWriteRequestIdentity();
  const key = useMemo(() => ({enabled:true,args:[request,page],scope:[stage,request,page,reload]}),[stage,request,page,reload]);
  const {data:queue,error:loadError} = useApprovalResource(segmentQueue,key,undefined,'Could not load segment approvals.');
  const proposing = stage === 'MAKER' && !selected;
  const allowed = selected && !isApprovalExpired(selected.expires_at,now) ? segmentDecisions(stage,selected.status) : [];
  function clear(row=null) { setSelected(row); setForm(EMPTY); setNote(''); setOtp(''); setDecision(''); setError(''); }
  function field(name,value) {setForm(current=>({...current,[name]:value}));}
  function refresh() {clear();setReload(v=>v+1);}
  async function submit(event) {
    event.preventDefault();
    if (inFlight.current || !/^\d{6}$/.test(otp) || note.trim().length < (proposing?10:1) || (!proposing && (hasApprovalDeadlinePassed(selected?.expires_at) || !allowed.includes(decision)))) return;
    inFlight.current=true;setBusy(true);setError('');setNotice('');
    try {
      const payload = proposing ? segmentPayload(form) : null;
      const requestId = identity.current.keyFor(stage,proposing?[payload,note.trim()]:[selected.id,decision,note.trim()]);
      const row = proposing ? await submitSegment(request,payload,note,otp,requestId) : await decideSegment(request,selected,stage,decision,note,otp,requestId);
      identity.current.clear();clear();setNotice(`Request #${row.id}: ${row.status.replaceAll('_',' ')}`);setReload(v=>v+1);onApplied?.();
    } catch (err) {setError(err.message || 'Segment approval failed.');}
    finally {setOtp('');setBusy(false);inFlight.current=false;}
  }
  const details=selected?.payload?.details;
  return <div className="return-management">
    <div className="return-tabs"><strong>Segment approvals · {stage}</strong><button type="button" disabled={busy} onClick={refresh}>Refresh</button></div>
    {(error||loadError)&&<div className="crm-error-banner" role="alert">{error||loadError}</div>}
    {notice&&<div className="crm-success-banner" role="status">{notice}</div>}
    <div className="return-columns">
      <SectionCard title={stage==='MAKER'?'My proposals':'Awaiting your decision'}>
        {stage==='MAKER'&&<button type="button" className="crm-button crm-button-primary" disabled={busy} onClick={()=>clear()}>New segment proposal</button>}
        <div className="return-stack">{queue?.results.map(row=><button className="return-queue-item" type="button" key={row.id} disabled={busy} aria-pressed={selected?.id===row.id} onClick={()=>clear(row)}><strong>#{row.id} · {row.payload.details.name}</strong><span>{row.status.replaceAll('_',' ')}</span></button>)}{!queue?.results.length&&<p>{loadError?'Queue unavailable.':queue?'No proposals.':'Loading queue…'}</p>}</div>
        <div className="return-pager"><button type="button" disabled={busy||page===1} onClick={()=>{clear();setPage(v=>v-1)}}>Previous</button><span>Page {page}</span><button type="button" disabled={busy||!queue?.next} onClick={()=>{clear();setPage(v=>v+1)}}>Next</button></div>
      </SectionCard>
      <SectionCard title={proposing?'Create segment proposal':'Proposal evidence'}>
        {!proposing&&!selected?<p>Select a request to inspect its rule and membership evidence.</p>:<form className="return-stack" onSubmit={submit}>
          {proposing&&<><label className="crm-form-field">Segment name<input required maxLength={150} disabled={busy} value={form.name} onChange={e=>field('name',e.target.value)}/></label><label className="crm-form-field">Matching rule<select disabled={busy} value={form.rule} onChange={e=>field('rule',e.target.value)}>{Object.entries(SEGMENT_RULES).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label><label className="crm-form-field">Description<textarea rows={3} maxLength={1000} disabled={busy} value={form.description} onChange={e=>field('description',e.target.value)}/></label><label className="crm-form-field">Status<select disabled={busy} value={form.status} onChange={e=>field('status',e.target.value)}><option>Active</option><option>Inactive</option></select></label></>}
          {details&&<div className="return-evidence"><h3>{details.name}</h3><p>{details.description}</p><p>Rule: {SEGMENT_RULES[details.rule]} · {details.is_active?'Active':'Inactive'}</p><p>Matching customers at submission: {selected.payload.member_count}</p><p>Maker: {selected.maker_reason}</p>{selected.review_note&&<p>Reviewer: {selected.review_note}</p>}<StatusBadge status={selected.status.replaceAll('_',' ')}/><small>Expires {new Date(selected.expires_at).toLocaleString()}</small></div>}
          {allowed.length>0&&<label className="crm-form-field">Decision<select required disabled={busy} value={decision} onChange={e=>setDecision(e.target.value)}><option value="">Choose</option>{allowed.map(value=><option key={value}>{value}</option>)}</select></label>}
          {(proposing||allowed.length>0)&&<><label className="crm-form-field">Reason / verification evidence<textarea required rows={3} minLength={proposing?10:1} maxLength={500} disabled={busy} value={note} onChange={e=>setNote(e.target.value)}/></label><label className="crm-form-field">Fresh authenticator code<input required type="password" autoComplete="one-time-code" inputMode="numeric" maxLength={6} disabled={busy} value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,''))}/></label><button type="submit" className="crm-button crm-button-primary" disabled={busy||otp.length!==6||note.trim().length<(proposing?10:1)||(!proposing&&!allowed.includes(decision))}>{busy?'Submitting…':proposing?'Submit for review':'Submit decision'}</button></>}
        </form>}
      </SectionCard>
    </div>
  </div>;
}
