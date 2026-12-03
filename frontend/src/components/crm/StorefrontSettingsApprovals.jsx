import { useMemo, useRef, useState } from 'react';
import { SectionCard, StatusBadge, EmptyState } from './CrmUI';
import { useApprovalResource } from '../../hooks/useApprovalResource';
import { useCurrentTime } from '../../hooks/useCurrentTime';
import { hasApprovalDeadlinePassed, isApprovalExpired } from '../../services/approvalExpiry';
import { createWriteRequestIdentity } from '../../services/writeRequestIdentity';
import { settingsQueue, settingsDecisions, decideSettings, settingsChanges, safeRasterLogo } from '../../services/storefrontSettingsApproval';

function PreviewValue({path,value}) {
  if (path === 'brand.logoImage') return safeRasterLogo(value) ? <img className="sf-approval-logo" src={value} alt="Store logo"/> : <span>{value ? 'Legacy or unsupported logo' : 'No image'}</span>;
  if (value === undefined) return <span>Not stored (storefront default)</span>;
  if (value === '') return <span>Empty</span>;
  if (typeof value === 'boolean') return <span>{value?'Enabled':'Disabled'}</span>;
  if (typeof value === 'string') return <span>{value}</span>;
  return <pre>{JSON.stringify(value,null,2)}</pre>;
}
export function SettingsComparison({before,after}) {
  const changes = useMemo(()=>settingsChanges(before,after),[before,after]);
  return <div className="sf-approval-comparison"><p>{changes.length} changed field{changes.length===1?'':'s'}. Review all changes before approval.</p>
    {!changes.length&&<EmptyState title="No changes" message="The proposed and published settings match."/>}
    {changes.map(({path,before:old,after:next})=><div className="sf-approval-change" key={path}><strong>{path}</strong><div className="sf-approval-pair"><div><small>Before</small><PreviewValue path={path} value={old}/></div><div><small>After</small><PreviewValue path={path} value={next}/></div></div></div>)}
  </div>;
}
export default function StorefrontSettingsApprovals({stage,request,history=false,onPublished}) {
  const now=useCurrentTime();
  const [page,setPage]=useState(1), [reload,setReload]=useState(0), [selectedId,setSelectedId]=useState(null);
  const [decision,setDecision]=useState(''), [note,setNote]=useState(''), [otp,setOtp]=useState('');
  const [busy,setBusy]=useState(false), [error,setError]=useState(''), [notice,setNotice]=useState('');
  const identity=useRef(null), inFlight=useRef(false);
  if(identity.current===null) identity.current=createWriteRequestIdentity();
  const key=useMemo(()=>({enabled:true,args:[request,page,history],scope:[request,stage,page,history,reload]}),[request,stage,page,history,reload]);
  const {data:queue,error:loadError}=useApprovalResource(settingsQueue,key);
  const selected=queue?.results.find(row=>row.id===selectedId);
  const allowed=selected&&!history&&!isApprovalExpired(selected.expires_at,now)?settingsDecisions(stage,selected.status):[];
  function clear(id=null){setSelectedId(id);setDecision('');setNote('');setOtp('');setError('');}
  function refresh(){clear();setNotice('');setPage(1);setReload(v=>v+1);}
  async function submit(event){
    event.preventDefault();
    if(inFlight.current||!selected||hasApprovalDeadlinePassed(selected.expires_at)||!allowed.includes(decision)||!note.trim()||!/^\d{6}$/.test(otp))return;
    inFlight.current=true;setBusy(true);setError('');setNotice('');
    try {
      const key=identity.current.keyFor(stage,[selected.id,decision,note.trim()]);
      const row=await decideSettings(request,selected,stage,decision,note,otp,key);
      identity.current.clear();clear();setNotice(`Approval #${row.id}: ${row.status.replaceAll('_',' ')}`);setPage(1);setReload(v=>v+1);
      if(row.status==='APPLIED')onPublished?.();
    }catch(err){setError(err.message||'Could not submit decision.');}
    finally{setOtp('');setBusy(false);inFlight.current=false;}
  }
  return <div className="sf-approval-workspace">
    {(error||loadError)&&<div className="crm-error-banner" role="alert">{error||loadError}</div>}
    {notice&&<div className="crm-success-banner" role="status">{notice}</div>}
    <div className="sf-approval-columns">
      <SectionCard title={history?'Publication history':stage==='MAKER'?'My proposals':'Awaiting your decision'} action={<button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={refresh}>Refresh</button>}>
        <div className="sf-approval-body">
          {queue?.results.map(row=><button key={row.id} type="button" className="sf-approval-row" aria-pressed={selectedId===row.id} disabled={busy} onClick={()=>clear(row.id)}><strong>#{row.id} · {row.payload?.details?.brand?.name||'Storefront settings'}</strong><StatusBadge status={row.status.replaceAll('_',' ')}/><small>{new Date(row.created_at).toLocaleString()}</small></button>)}
          {!queue?.results.length&&<EmptyState title={loadError?'Records unavailable':queue?'No records':'Loading records'} message={queue?'New eligible records will appear here.':''}/>}
          <div className="sf-approval-pager"><button type="button" className="crm-button crm-button-secondary" disabled={busy||page===1} onClick={()=>{clear();setPage(v=>v-1);}}>Previous</button><span>Page {page}</span><button type="button" className="crm-button crm-button-secondary" disabled={busy||!queue?.next} onClick={()=>{clear();setPage(v=>v+1);}}>Next</button></div>
        </div>
      </SectionCard>
      <SectionCard title="Publication evidence">
        <div className="sf-approval-body">
          {!selected?<EmptyState title="No proposal selected" message="Select a record to inspect its settings and approval evidence."/>:<>
            <StatusBadge status={selected.status.replaceAll('_',' ')}/><p><strong>Maker:</strong> {selected.maker_reason}</p>
            {selected.review_note&&<p><strong>Reviewer:</strong> {selected.review_note}</p>}{selected.approval_note&&<p><strong>Approver:</strong> {selected.approval_note}</p>}
            <small>Expires {new Date(selected.expires_at).toLocaleString()}</small>
            <SettingsComparison before={selected.payload.before} after={selected.payload.details}/>
            {allowed.length>0&&<form className="sf-approval-decision" onSubmit={submit}>
              <label className="crm-form-field">Decision<select required disabled={busy} value={decision} onChange={e=>setDecision(e.target.value)}><option value="">Choose decision</option>{allowed.map(value=><option key={value} value={value}>{value==='verify'?'Verify and forward':value==='approve'?'Approve and publish':'Reject'}</option>)}</select></label>
              <label className="crm-form-field">Verification / decision note<textarea required maxLength={500} rows={3} disabled={busy} value={note} onChange={e=>setNote(e.target.value)}/></label>
              <label className="crm-form-field">Fresh authenticator code<input required type="password" inputMode="numeric" autoComplete="one-time-code" maxLength={6} disabled={busy} value={otp} onChange={e=>setOtp(e.target.value.replace(/\D/g,''))}/></label>
              <small>Choose a decision, enter a note and a six-digit authenticator code.</small>
              <button className="crm-button crm-button-primary" type="submit" disabled={busy||!allowed.includes(decision)||!note.trim()||otp.length!==6}>{busy?'Submitting…':'Submit decision'}</button>
            </form>}
          </>}
        </div>
      </SectionCard>
    </div>
  </div>;
}
