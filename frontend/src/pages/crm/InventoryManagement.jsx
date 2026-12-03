import {useCallback,useEffect,useState} from "react";
import {RefreshCw, Package, RotateCcw, History} from "lucide-react";
import "../../styles/inventory-workspace.css";
import {useAuth} from "../../context/AuthContext";
import {getInventoryMovements} from "../../services/crmCommerceOpsApiService";
import {crmInventoryMode} from "../../services/crmService";
import {readInventoryPolicy} from "../../services/inventoryApprovalService";
import InventoryApprovalWorkspace from "../../components/crm/InventoryApprovalWorkspace";
import ReturnDispositionWorkspace from "../../components/crm/ReturnDispositionWorkspace";
import {EmptyState,MetricCard,PageHeader,SectionCard,StatusBadge} from "../../components/crm/CrmUI";

const dateLabel = value => value ? new Date(value).toLocaleString("en-IN", {dateStyle:"medium",timeStyle:"short"}) : "—";
function InventoryHistory({request,version}) {
  const [movements,setMovements]=useState([]),[search,setSearch]=useState(""),[typeFilter,setTypeFilter]=useState("All"),[loading,setLoading]=useState(true),[error,setError]=useState("");
  const [summary,setSummary]=useState(null);
  useEffect(()=>{let live=true;setSummary(null);request("/api/crm/inventory/summary/").then(data=>{if(live)setSummary(data);}).catch(()=>{if(live)setSummary(null);});return()=>{live=false;};},[request,version]);
  useEffect(()=>{let live=true;setLoading(true);setError("");getInventoryMovements({search,movementType:typeFilter},request).then(rows=>{if(live)setMovements(rows);}).catch(err=>{if(live){setMovements([]);setError(err.message||"Movement history unavailable.");}}).finally(()=>{if(live)setLoading(false);});return()=>{live=false;};},[request,search,typeFilter,version]);
  return <>{summary&&<div className="crm-metrics-grid"><MetricCard label="Catalogue products" value={summary.products} tone="blue"/><MetricCard label="Units in stock" value={Number(summary.units).toLocaleString("en-IN")} tone="green"/><MetricCard label="Low stock" value={summary.low_stock} note="Active products, 5 or fewer units" tone="orange"/><MetricCard label="Recent movements" value={movements.length} note="Filtered, latest 300" tone="purple"/></div>}{error&&<div role="alert" className="crm-error-banner">{error}</div>}
    <SectionCard title="Inventory movement history" subtitle="Recorded inventory movements.">
      <div className="crm-toolbar">
        <label className="crm-search-field"><input value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Search product, SKU or notes…"/></label>
        <label className="crm-filter-field"><span>Movement</span><select value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}><option value="All">All types</option><option value="RESTOCK">Restock</option><option value="DAMAGE">Damage</option><option value="RETURN">Return</option><option value="ADJUSTMENT">Adjustment</option><option value="COUNT_CORRECTION">Count correction</option></select></label>
        <span className="crm-result-count">{movements.length} movements</span>
      </div>
      {loading ? <div className="crm-loading">Loading inventory…</div> : movements.length === 0 ? <EmptyState title="No stock movements yet" message="Approved stock changes will appear here."/> : <div className="crm-table-wrap"><table className="crm-table"><thead><tr><th>When</th><th>Product / SKU</th><th>Type</th><th>Change</th><th>Before</th><th>After</th><th>Actor</th><th>Reason</th></tr></thead><tbody>{movements.map((item) => <tr key={item.id}><td>{dateLabel(item.createdAt)}</td><td><strong>{item.productName}</strong><small>{item.sku}</small></td><td><StatusBadge status={item.movementType.replaceAll("_", " ")}/></td><td><strong className={item.quantityDelta > 0 ? "crm-stock-positive" : "crm-stock-negative"}>{item.quantityDelta > 0 ? "+" : ""}{item.quantityDelta}</strong></td><td>{item.stockBefore}</td><td>{item.stockAfter}</td><td>{item.actorEmail}</td><td>{item.reason}</td></tr>)}</tbody></table></div>}
    </SectionCard>
  </>;
}
export default function InventoryManagement(){
  const {authenticatedRequest}=useAuth();
  const [policy,setPolicy]=useState(null),[error,setError]=useState(""),[version,setVersion]=useState(0),[historyVersion,setHistoryVersion]=useState(0);
  const refreshPolicy=useCallback(()=>{setVersion(v=>v+1);setHistoryVersion(v=>v+1);},[]);
  useEffect(()=>{if(crmInventoryMode!=="api")return;let live=true;setError("");readInventoryPolicy(authenticatedRequest).then(data=>{if(live)setPolicy(data);}).catch(err=>{if(live){setPolicy(null);setError(err.message||"Policy unavailable.");}});return()=>{live=false;};},[authenticatedRequest,version]);
  const showHistory=policy&&(!policy.stage||policy.stage==="MAKER");
  return <div className="crm-page crm-inventory-page"><PageHeader title="Inventory Management" description="Manual stock adjustments and inspected return disposition" action={<button className="crm-button crm-button-secondary" type="button" onClick={refreshPolicy}><RefreshCw size={14}/> Refresh</button>}/>
    {crmInventoryMode!=="api"?<div className="crm-demo-notice">Set VITE_CRM_INVENTORY_MODE=api to use inventory.</div>:<>
      {policy&&<nav className="inventory-navigation" aria-label="Inventory sections">
        <a href="#inventory-stock"><Package size={18}/><span><strong>Stock adjustments</strong><small>Manual stock changes</small></span></a>
        <a href="#inventory-returns"><RotateCcw size={18}/><span><strong>Returned inventory</strong><small>Restock and disposition</small></span></a>
        {showHistory&&<a href="#inventory-history"><History size={18}/><span><strong>Stock history</strong><small>Stock levels and movements</small></span></a>}
      </nav>}
      <div id="inventory-stock" className="inventory-section">{error?<div className="crm-error-banner" role="alert">{error}</div>:!policy?<p role="status">Checking inventory policy…</p>:policy.enabled&&policy.stage?<InventoryApprovalWorkspace key={policy.stage} stage={policy.stage} request={authenticatedRequest} onApplied={()=>setHistoryVersion(v=>v+1)} onPolicyRefresh={refreshPolicy}/>:<div className="crm-demo-notice">{policy.enabled?"Read-only access. No inventory approval authority assigned.":"Inventory approval is disabled. Read-only access."}</div>}</div>
      {policy&&<div id="inventory-returns" className="inventory-section"><ReturnDispositionWorkspace request={authenticatedRequest} version={version} onApplied={()=>setHistoryVersion(v=>v+1)}/></div>}
      {showHistory&&<div id="inventory-history" className="inventory-section"><InventoryHistory request={authenticatedRequest} version={historyVersion}/></div>}
    </>}
  </div>;
}
