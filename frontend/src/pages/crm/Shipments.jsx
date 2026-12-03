import {useCallback,useEffect,useMemo,useState} from 'react';
import {RefreshCw,Truck,ClipboardCheck} from 'lucide-react';
import {useAuth} from '../../context/AuthContext';
import {getOrderShipments} from '../../services/crmOrderOperationsApiService';
import {readShipmentPolicy} from '../../services/shipmentApproval';
import {crmShipmentsMode} from '../../services/crmService';
import {EmptyState,MetricCard,PageHeader,SectionCard,StatusBadge} from '../../components/crm/CrmUI';
import ShipmentApprovalWorkspace from '../../components/crm/ShipmentApprovalWorkspace';
import '../../styles/order-management.css';
const STATUSES=['PREPARING','LABEL_CREATED','IN_TRANSIT','OUT_FOR_DELIVERY','DELIVERED','EXCEPTION','RETURN_TO_SENDER','CANCELLED'];
const label=v=>String(v||'—').replaceAll('_',' ');
export default function Shipments(){
 const {authenticatedRequest:request}=useAuth();
 const [policy,setPolicy]=useState(null),[policyError,setPolicyError]=useState(''),[rows,setRows]=useState([]),[error,setError]=useState(''),[loading,setLoading]=useState(true),[view,setView]=useState('records'),[search,setSearch]=useState(''),[status,setStatus]=useState('All'),[reload,setReload]=useState(0);
 const refresh=useCallback(()=>setReload(v=>v+1),[]);
 useEffect(()=>{let live=true;setPolicyError('');if(crmShipmentsMode!=='api')return;readShipmentPolicy(request).then(p=>{if(live)setPolicy(p);}).catch(e=>{if(live){setPolicy(null);setPolicyError(e.message||'Approval policy unavailable.');}});return()=>{live=false;};},[request,reload]);
 useEffect(()=>{let live=true;setLoading(true);setError('');if(crmShipmentsMode!=='api'){setLoading(false);return;}getOrderShipments({search,status},request).then(d=>{if(live)setRows(d);}).catch(e=>{if(live){setRows([]);setError(e.message||'Shipment records unavailable.');}}).finally(()=>{if(live)setLoading(false);});return()=>{live=false;};},[request,search,status,reload]);
 const metrics=useMemo(()=>({prepared:rows.filter(r=>r.status==='PREPARING').length,moving:rows.filter(r=>['IN_TRANSIT','OUT_FOR_DELIVERY'].includes(r.status)).length,delivered:rows.filter(r=>r.status==='DELIVERED').length}),[rows]);
 return <div className="crm-page crm-orders-page"><PageHeader title="Shipment Tracking" description="Packing, courier handover and delivery status." action={<button className="crm-button crm-button-secondary" type="button" onClick={refresh}><RefreshCw size={14}/> Refresh</button>}/>
 {crmShipmentsMode!=='api'&&<div className="crm-demo-notice">Enable VITE_CRM_SHIPMENTS_MODE=api. Shipment writes are disabled here.</div>}
 {policyError&&<div className="crm-error-banner" role="alert">{policyError}</div>}
 <nav className="crm-orders-navigation" aria-label="Shipment views"><button type="button" aria-pressed={view==='records'} onClick={()=>setView('records')}><Truck size={15}/> Shipment records</button>{policy?.enabled&&policy.stage?<button type="button" aria-pressed={view==='approvals'} onClick={()=>setView('approvals')}><ClipboardCheck size={15}/> Shipment approvals <span className="crm-orders-role">{policy.stage.toLowerCase()}</span></button>:<span className="crm-orders-readonly">Read-only · {policy?.enabled?'No approval authority':'Approval policy unavailable or disabled'}</span>}</nav>
 {view==='approvals'&&policy?.enabled&&policy.stage?<div className="crm-orders-view"><ShipmentApprovalWorkspace stage={policy.stage} request={request} onApplied={refresh} onPolicyRefresh={refresh}/></div>:<div className="crm-orders-view">
 <div className="crm-metrics-grid"><MetricCard label="Shipment records" value={rows.length} note="Matching records" tone="blue"/><MetricCard label="Packed / preparing" value={metrics.prepared} note="Awaiting handover" tone="orange"/><MetricCard label="In transit" value={metrics.moving} note="Recorded dispatch" tone="green"/><MetricCard label="Delivered" value={metrics.delivered} note="Existing records" tone="purple"/></div>
 <SectionCard title="Shipment records" subtitle="All changes require approval. Carrier evidence is staff-attested; no live courier integration."><div className="crm-toolbar"><label className="crm-search-field"><input value={search} onChange={e=>setSearch(e.target.value)} placeholder="Search order, carrier or tracking number…"/></label><label className="crm-filter-field"><span>Status</span><select value={status} onChange={e=>setStatus(e.target.value)}><option>All</option>{STATUSES.map(v=><option key={v} value={v}>{label(v)}</option>)}</select></label><span className="crm-result-count">{rows.length} records</span></div>{error&&<div className="crm-error-banner" role="alert">{error}</div>}{loading?<p role="status">Loading shipments…</p>:!rows.length?<EmptyState title="No shipment records" message="Approved packing requests appear here."/>:<div className="crm-table-wrap"><table className="crm-table crm-orders-table"><thead><tr><th>Order / customer</th><th>Carrier / tracking</th><th>Status</th><th>Shipped</th><th>ETA</th></tr></thead><tbody>{rows.map(r=><tr key={r.id}><td><strong>{r.orderNumber}</strong><small>{r.customerName}</small></td><td><strong>{r.carrier}</strong><small>{r.trackingNumber}</small></td><td><StatusBadge status={label(r.status)}/></td><td>{r.shippedAt?new Date(r.shippedAt).toLocaleString('en-IN'):'—'}</td><td>{r.estimatedDelivery||'—'}</td></tr>)}</tbody></table></div>}</SectionCard></div>}
 </div>;
}
