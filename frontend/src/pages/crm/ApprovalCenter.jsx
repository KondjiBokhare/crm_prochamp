import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { RefreshCw, ArrowUpRight } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { PAGE_PERMISSION_REGISTRY } from '../../auth/roles';
import { canUserAccessPage } from '../../services/staffUserService';
import { fetchApprovalCenter, chartSlices, STATUS_LABELS, STATUS_COLORS } from '../../services/approvalCenter';
import { PageHeader, MetricCard, SectionCard } from '../../components/crm/CrmUI';
import '../../styles/approvalCenter.css';

const moduleLabel=key=>PAGE_PERMISSION_REGISTRY[key]?.sidebar?.label||key;
const formatDate=value=>new Date(value).toLocaleString('en-IN',{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit'});
function StatusChart({counts,onFilter}){
  const slices=chartSlices(counts),total=slices.reduce((sum,s)=>sum+s.count,0);
  return <SectionCard title="Approval status"><div className="ac-status-chart">
    <svg viewBox="0 0 120 120" role="img" aria-label={`${total} visible proposals; status breakdown below`}>
      <circle cx="60" cy="60" r="43" fill="none" stroke="#e2e8f0" strokeWidth="16"/>
      {slices.filter(s=>s.fraction>0).map(s=><circle key={s.key} cx="60" cy="60" r="43" fill="none" stroke={STATUS_COLORS[s.key]} strokeWidth="16" pathLength="100" strokeDasharray={`${s.fraction*100} ${100-s.fraction*100}`} strokeDashoffset={-s.offset*100} transform="rotate(-90 60 60)"/>)}
      <text x="60" y="59" textAnchor="middle" className="ac-donut-number">{total}</text><text x="60" y="73" textAnchor="middle" className="ac-donut-label">Proposals</text>
    </svg><div className="ac-legend">{slices.map(s=><button key={s.key} type="button" onClick={()=>onFilter(s.key)}><span className="ac-dot" style={{background:STATUS_COLORS[s.key]}}/><span>{STATUS_LABELS[s.key]}</span><strong>{s.count}</strong></button>)}</div></div></SectionCard>;
}
function ModuleChart({modules,onFilter}){
  const max=Math.max(1,...modules.map(m=>m.pending_review+m.pending_approval));
  return <SectionCard title="Pending by module"><div className="ac-module-chart">{modules.length===0?<p>No enabled modules.</p>:modules.map(m=><button type="button" key={m.module} onClick={()=>onFilter(m.module)} className="ac-module-row"><span>{moduleLabel(m.module)}</span><span className="ac-bar-track"><span style={{width:`${100*m.pending_review/max}%`,background:STATUS_COLORS.PENDING_REVIEW}}/><span style={{width:`${100*m.pending_approval/max}%`,background:STATUS_COLORS.PENDING_APPROVAL}}/></span><strong>{m.pending_review+m.pending_approval}</strong></button>)}</div><div className="ac-chart-key"><span><i style={{background:STATUS_COLORS.PENDING_REVIEW}}/>Review</span><span><i style={{background:STATUS_COLORS.PENDING_APPROVAL}}/>Approval</span></div></SectionCard>;
}
function TrendChart({trend}){
  const max=Math.max(1,...trend.map(d=>d.count));
  return <SectionCard title="Submissions · 7 days (UTC)"><div className="ac-trend">{trend.map(d=><div className="ac-trend-col" key={d.date}><strong>{d.count}</strong><div className="ac-trend-track"><div style={{height:`${100*d.count/max}%`}}/></div><span>{d.date.slice(5)}</span></div>)}</div></SectionCard>;
}
export default function ApprovalCenter(){
  const {user,authenticatedRequest}=useAuth();
  const [data,setData]=useState(null),[error,setError]=useState(''),[loading,setLoading]=useState(true),[module,setModule]=useState(''),[status,setStatus]=useState(''),[page,setPage]=useState(1),[refresh,setRefresh]=useState(0);
  useEffect(()=>{let active=true;setLoading(true);fetchApprovalCenter(authenticatedRequest,{module,status,page}).then(result=>{if(active){setData(result);setError('');setLoading(false)}}).catch(err=>{if(active){setData(null);setError(err?.message||'Unable to load approvals.');setLoading(false)}});return()=>{active=false}},[authenticatedRequest,user?.id,user?.organizationId,module,status,page,refresh]);
  function changeFilter(setter,value){setLoading(true);setPage(1);setter(value);setRefresh(x=>x+1)}
  const counts=data?.counts;
  return <div className="crm-page approval-center"><PageHeader eyebrow="WORKSPACE" title="Approval control center" description={data?.overview?'Organization overview · read-only':'Your approval workspace'} action={<button className="crm-button crm-button-secondary" disabled={loading} onClick={()=>{setLoading(true);setRefresh(x=>x+1)}}><RefreshCw size={15}/> Refresh</button>}/>
    {loading&&<div className="crm-loading" role="status">Loading approvals…</div>}
    {!loading&&error&&<div className="crm-error-banner" role="alert">{error} <button type="button" className="crm-button crm-button-secondary" onClick={()=>{setModule('');setStatus('');setPage(1);setLoading(true);setRefresh(x=>x+1)}}>Reset & retry</button></div>}
    {!loading&&data&&<><div className="crm-metrics-grid ac-metrics">{Object.entries(STATUS_LABELS).map(([key,label])=><MetricCard key={key} label={label} value={counts[key]} tone={{PENDING_REVIEW:'orange',PENDING_APPROVAL:'blue',APPLIED:'green',REJECTED:'purple',EXPIRED:'orange'}[key]}/>)}</div>
      <div className="ac-charts"><StatusChart counts={counts} onFilter={v=>changeFilter(setStatus,v)}/><ModuleChart modules={data.modules} onFilter={v=>changeFilter(setModule,v)}/><TrendChart trend={data.trend}/></div>
      <SectionCard title="Approval records" action={<span className="ac-count">{data.count} records</span>}><div className="ac-filters"><select aria-label="Filter module" value={module} onChange={e=>changeFilter(setModule,e.target.value)}><option value="">All modules</option>{data.modules.map(m=><option key={m.module} value={m.module}>{moduleLabel(m.module)} · {m.stage}</option>)}</select><select aria-label="Filter status" value={status} onChange={e=>changeFilter(setStatus,e.target.value)}><option value="">All statuses</option>{Object.entries(STATUS_LABELS).map(([k,v])=><option key={k} value={k}>{v}</option>)}</select><button className="crm-button crm-button-secondary" type="button" onClick={()=>{setModule('');setStatus('');setPage(1);setLoading(true);setRefresh(x=>x+1)}}>Clear</button></div>
      <div className="crm-table-wrap"><table className="crm-table"><thead><tr><th>ID</th><th>Module</th><th>Action</th><th>Status</th><th>Submitted</th><th>Expires</th>{!data.overview&&<th>Workspace</th>}</tr></thead><tbody>{data.results.map(row=><tr key={row.id}><td>#{row.id}</td><td>{moduleLabel(row.module)}</td><td>{row.action.replaceAll('_',' ')}</td><td><span className="ac-status-pill" style={{color:STATUS_COLORS[row.display_status]}}>{STATUS_LABELS[row.display_status]}</span></td><td>{formatDate(row.created_at)}</td><td>{formatDate(row.expires_at)}</td>{!data.overview&&<td>{canUserAccessPage(user,row.module)&&<Link className="crm-text-link" to={PAGE_PERMISSION_REGISTRY[row.module].route}>Open <ArrowUpRight size={12}/></Link>}</td>}</tr>)}{data.results.length===0&&<tr><td colSpan={data.overview?6:7}>No matching approvals.</td></tr>}</tbody></table></div>
      <div className="ac-pagination"><button className="crm-button crm-button-secondary" disabled={!data.previous} onClick={()=>{setLoading(true);setPage(p=>p-1)}}>Previous</button><span>Page {page}</span><button className="crm-button crm-button-secondary" disabled={!data.next} onClick={()=>{setLoading(true);setPage(p=>p+1)}}>Next</button></div></SectionCard></>}
  </div>;
}
