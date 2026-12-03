import { useApprovalResource } from "../../hooks/useApprovalResource";
import { isApprovalExpired } from "../../services/approvalExpiry";
import { useCurrentTime } from "../../hooks/useCurrentTime";
import { useMemo, useEffect, useRef, useState } from "react";
import { ClipboardCheck, FilePlus2, RefreshCw, ShieldCheck } from "lucide-react";
import { EmptyState, SectionCard, StatusBadge } from "./CrmUI";
import { createWriteRequestIdentity } from "../../services/writeRequestIdentity";
import { listProductApprovals, productProposal, submitProductApproval, decideProductApproval, allowedProductDecisions, productActions, readProductChangeTarget, productDetailsForm, productChangeProposal } from "../../services/productApprovalService";
import { BULK_MAX_BYTES, parseBulkProductCsv, bulkValidationMessage } from "../../services/bulkProductApproval";
import "../../styles/category-approval.css";
import "../../styles/product-approval.css";

const blank = () => ({name:"", sku:"", brand:"", category_id:"", subcategory:"", price:"", mrp:"", stock:"0", status:"Draft", images:"", short_description:"", specs:"", highlights:"", tags:""});
const titles = {MAKER:"Maker · My proposals", REVIEWER:"Reviewer · Verification queue", APPROVER:"Approver · Final approval queue"};
const labels = {verify:"Verify and forward", approve:"Approve and apply", reject:"Reject request"};
const date = value => value ? new Date(value).toLocaleString() : "—";
const expired = (row, now) => ["PENDING_REVIEW", "PENDING_APPROVAL"].includes(row.status) && isApprovalExpired(row.expires_at, now);
const display = value => Array.isArray(value) ? value.join("\n") || "—" : String(value ?? "—");
function BulkPreview({products, categories = []}) {
  return <div className="crm-bulk-preview">
    <div className="crm-bulk-summary"><strong>{products.length} products</strong><span>{products.reduce((sum,p)=>sum+p.stock,0)} opening stock units</span></div>
    {products.map((p,i)=><details key={i} className="crm-bulk-row"><summary><span>#{i+1} · {p.name}</span><span>{p.sku} · ₹{p.price} · {p.stock} units · {p.status}</span></summary><div className="crm-product-approval-evidence"><dl>{[["Brand",p.brand],["Category",`${p.category_name || categories.find(c=>c.id===p.category_id)?.name || "Category"} (#${p.category_id})`],["Subcategory",p.subcategory],["Price (INR)",p.price],["MRP (INR)",p.mrp],["Stock",p.stock],["Status",p.status],["Category version",p.category_updated_at ? date(p.category_updated_at) : "Captured on submission"]].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value ?? "—"}</dd></div>)}</dl>{[["Description",p.short_description],["Specifications",p.specs],["Images",p.images],["Highlights",p.highlights],["Tags",p.tags]].map(([label,value])=><div key={label} className="crm-product-approval-detail"><strong>{label}</strong><p>{display(value)}</p></div>)}</div></details>)}
  </div>;
}
function Evidence({row}) {
  const p = row.payload;
  if(row.action === "BULK_CREATE") return <div className="crm-product-approval-evidence"><BulkPreview products={p.products || []}/>{[["Maker justification",row.maker_reason],["Reviewer evidence",row.review_note],["Final decision note",row.approval_note]].map(([label,value])=><div className="crm-product-approval-detail" key={label}><strong>{label}</strong><p>{value || "—"}</p></div>)}</div>;
  if(row.action !== "CREATE") return <div className="crm-product-approval-evidence">
    <dl>{[["Operation",productActions[row.action]],["Product",`${p.name} (#${p.product_id})`],["SKU",p.sku],["Resulting category",`${p.category_name} (#${p.category_id})`],["Product version",date(p.expected_updated_at)]].map(([label,value])=><div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}</dl>
    <div className="crm-product-change-comparison">{Object.entries(p.changes || {}).map(([field,value])=><div key={field}><strong>{field.replaceAll("_"," ")}</strong><div className="crm-product-change-pair"><div><small>Before</small><p>{display(p.before?.[field])}</p></div><div><small>Proposed</small><p>{display(value)}</p></div></div></div>)}</div>
    {[["Maker justification",row.maker_reason],["Reviewer evidence",row.review_note],["Final decision note",row.approval_note]].map(([label,value])=><div className="crm-product-approval-detail" key={label}><strong>{label}</strong><p>{value || "—"}</p></div>)}
  </div>;
  return <div className="crm-product-approval-evidence">
    <dl>{[["Product",p.name],["SKU",p.sku],["Brand",p.brand],["Category",`${p.category_name} (#${p.category_id})`],["Subcategory",p.subcategory],["Selling price (INR)",p.price],["MRP (INR)",p.mrp],["Opening stock",p.stock],["Proposed status",p.status],["Category snapshot",date(p.category_updated_at)]].map(([label,value]) => <div key={label}><dt>{label}</dt><dd>{value ?? "—"}</dd></div>)}</dl>
    {[["Description",p.short_description],["Specifications",p.specs],["Highlights",p.highlights],["Tags",p.tags],["Image URLs",p.images],["Maker justification",row.maker_reason],["Reviewer evidence",row.review_note],["Final decision note",row.approval_note]].map(([label,value]) => <div className="crm-product-approval-detail" key={label}><strong>{label}</strong><p>{Array.isArray(value) ? value.join("\n") || "—" : value || "—"}</p></div>)}
  </div>;
}
export default function ProductApprovalWorkspace({stage, request, categories = [], products = [], onApplied, onPolicyRefresh}) {
  const now = useCurrentTime();
  const [form,setForm] = useState(blank), [page,setPage] = useState(1), [reload,setReload] = useState(0);
  const [selected,setSelected] = useState(null), [decision,setDecision] = useState(""), [note,setNote] = useState(""), [otp,setOtp] = useState("");
  const [operation,setOperation] = useState("CREATE"), [productId,setProductId] = useState(""), [existing,setExisting] = useState(null), [original,setOriginal] = useState(null), [edit,setEdit] = useState(null), [loadingProduct,setLoadingProduct] = useState(false);
  const [bulk,setBulk] = useState(null), [bulkReading,setBulkReading] = useState(false);
  const bulkGeneration = useRef(0);
  function resetBulk(){bulkGeneration.current+=1;setBulk(null);setBulkReading(false);}
  async function loadBulk(event){
    const file=event.target.files?.[0];event.target.value="";resetBulk();setError("");setOtp("");
    if(!file)return;
    if(!file.name.toLowerCase().endsWith(".csv") || file.size>BULK_MAX_BYTES){setError("Select a CSV file up to 256 KiB.");return;}
    const generation=bulkGeneration.current;setBulkReading(true);
    try{const products=parseBulkProductCsv(await file.text(),categories);if(generation===bulkGeneration.current)setBulk({name:file.name,products});}
    catch(err){if(generation===bulkGeneration.current)setError(err.message || "Invalid CSV.");}
    finally{if(generation===bulkGeneration.current)setBulkReading(false);}
  }
  const loadGeneration = useRef(0);
  useEffect(()=>()=>{loadGeneration.current+=1;bulkGeneration.current+=1;},[]);
  const [busy,setBusy] = useState(false), [error,setError] = useState(""), [notice,setNotice] = useState("");
  const inFlight = useRef(false), identity = useRef(null);
  if (identity.current === null) { identity.current = createWriteRequestIdentity(); }
  const queueRequestKey = useMemo(() => ({ args: [request,page], scope: [request,page,reload,stage], enabled: true }), [request,page,reload,stage]);
  const { data: queue } = useApprovalResource(listProductApprovals, queueRequestKey, setError, "Queue unavailable.");
  const target = categories.find(c => String(c.id) === form.category_id);
  const canSubmit = operation === "BULK_CREATE" ? Boolean(bulk?.products.length && !bulkReading) : operation === "CREATE" ? Boolean(target && (form.status !== "Active" || target.active)) : Boolean(existing && edit && !loadingProduct && (operation !== "SET_STATUS" || edit.status !== existing.status));
  function resetProduct(){loadGeneration.current+=1;setExisting(null);setOriginal(null);setEdit(null);setLoadingProduct(false);}
  async function loadProduct(){
    resetProduct(); const generation=loadGeneration.current; setLoadingProduct(true);setError("");setOtp("");
    try {const product=await readProductChangeTarget(request,productId);if(generation!==loadGeneration.current)return;const values=productDetailsForm(product,categories);setExisting(product);setOriginal(values);setEdit({...values});}
    catch(err){if(generation===loadGeneration.current)setError(err.message || "Product unavailable.");}
    finally{if(generation===loadGeneration.current)setLoadingProduct(false);}
  }
  function editField(name,label,maxLength,multiline=false){const props={value:edit[name],maxLength,disabled:busy,onChange:e=>setEdit(f=>({...f,[name]:e.target.value}))};return <label className="crm-form-field"><span>{label}</span>{multiline?<textarea rows={3} {...props}/>:<input {...props}/>}</label>;}
  function clearDecision(){setSelected(null);setDecision("");setNote("");setOtp("");}
  function refresh(){clearDecision();setPage(1);setReload(v=>v+1);}
  function field(name,label,props={}) { return <label className="crm-form-field"><span>{label}</span><input {...props} value={form[name]} disabled={busy} onChange={e=>setForm(f=>({...f,[name]:e.target.value}))}/></label>; }
  function area(name,label,limit,placeholder="") {return <label className="crm-form-field"><span>{label}</span><textarea rows={3} maxLength={limit} placeholder={placeholder} disabled={busy} value={form[name]} onChange={e=>setForm(f=>({...f,[name]:e.target.value}))}/></label>;}
  async function save(event){
    event.preventDefault();
    if(inFlight.current || !note.trim() || !/^\d{6}$/.test(otp) || (stage === "MAKER" ? !canSubmit : (!selected || expired(selected, Date.now()) || !allowedProductDecisions(stage,selected.status).includes(decision)))) return;
    inFlight.current=true;setBusy(true);setError("");setNotice("");
    try {
      const payload = stage === "MAKER" ? (operation === "BULK_CREATE" ? {products:bulk.products} : operation === "CREATE" ? productProposal(form) : productChangeProposal(operation,existing,original,edit)) : null;
      const key = identity.current.keyFor(stage,stage === "MAKER" ? [operation,payload,note.trim()] : [selected.id,decision,note.trim()]);
      const result = stage === "MAKER" ? await submitProductApproval(request,payload,note,otp,key,operation) : await decideProductApproval(request,selected,stage,decision,note,otp,key);
      identity.current.clear(); if(stage === "MAKER"){setForm(blank());resetProduct();resetBulk();setProductId("");}
      setNotice(`Request #${result.id}: ${result.status.replaceAll("_"," ")}${result.status === "APPLIED" ? " — product change applied." : "."}`);
      if(result.status === "APPLIED")onApplied(); refresh();
    } catch(err) {
      setError(err.status === 0 || err.status >= 500 || err.payload?.code === "write_contention" ? "Outcome may be uncertain. Check the queue or retry the unchanged request with a fresh OTP; the same request ID will be used." : bulkValidationMessage(err) || err.message || "Request failed.");
      if(err.status === 404 || (err.status === 409 && err.payload?.code !== "write_contention") || (err.status === 403 && !String(err.payload?.code || "").startsWith("step_up"))){refresh();onPolicyRefresh();}
    } finally{setOtp("");inFlight.current=false;setBusy(false);}
  }
  const proof = <><label className="crm-form-field"><span>{stage === "MAKER" ? "Business justification" : "Decision note"} *</span><textarea required maxLength={500} rows={3} value={note} disabled={busy} onChange={e=>setNote(e.target.value)}/></label><label className="crm-form-field"><span>Fresh authenticator code *</span><input required type="password" autoComplete="one-time-code" inputMode="numeric" pattern="[0-9]{6}" maxLength={6} value={otp} disabled={busy} onChange={e=>setOtp(e.target.value.replace(/\D/g,"").slice(0,6))}/></label><p className="crm-approval-security-note"><ShieldCheck size={18}/><span>Three independent employees must act. Use a fresh authenticator code. Requests expire after 24 hours.</span></p></>;
  return <SectionCard className="crm-approval-workspace crm-product-approval" title={titles[stage]} subtitle="Independent final approval applies catalogue creation, bulk creation, detail, status and price changes." action={<button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={()=>{setError("");refresh();onPolicyRefresh();}}><RefreshCw size={14}/> Refresh queue and policy</button>}>
    <div className="crm-approval-body">
      <ol className="crm-approval-steps" aria-label="Approval workflow">{["MAKER","REVIEWER","APPROVER"].map((role,i)=><li key={role} className={role===stage?"is-current":""} aria-current={role===stage?"step":undefined}><span className="crm-approval-step-number">{i+1}</span><span><strong>{["Maker","Reviewer","Approver"][i]}</strong><small>{["Submit product","Verify evidence","Final decision"][i]}</small></span></li>)}</ol>
      {error && <div className="crm-error-banner" role="alert">{error}</div>}{notice && <div className="crm-success-banner" role="status">{notice}</div>}
      {stage === "MAKER" && <form className="crm-approval-form" onSubmit={save}>
        <div className="crm-approval-panel-heading"><FilePlus2 size={20}/><div><h3>Product proposal</h3><p>Select an operation.</p></div></div>
        <label className="crm-form-field"><span>Operation *</span><select disabled={busy} value={operation} onChange={e=>{setOperation(e.target.value);resetProduct();resetBulk();setProductId("");clearDecision();setError("");}}>{Object.entries(productActions).map(([value,label])=><option key={value} value={value}>{label}</option>)}</select></label>
        {operation === "BULK_CREATE" ? <div className="crm-bulk-upload">
        <div className="crm-bulk-summary"><strong>Import CSV proposal</strong><a href="/product-approval-template.csv" download>Download template</a></div>
        <p>1–100 products per CSV format · 256 KiB. Hourly staff quota counts each product at submission, verification and final approval (normally at most 25 per batch). Split larger batches. No products are created until final approval.</p>
        <details><summary>Available category IDs</summary><div className="crm-bulk-categories">{categories.map(c=><span key={c.id}>{c.id} — {c.name}{c.active?"":" (Inactive)"}</span>)}</div></details>
        <label className="crm-form-field"><span>CSV file</span><input type="file" accept=".csv,text/csv" disabled={busy || bulkReading} onChange={loadBulk}/></label>
        {bulkReading && <p role="status">Validating CSV…</p>}{bulk && <><strong>{bulk.name}</strong><BulkPreview products={bulk.products} categories={categories}/></>}
        </div> : operation === "CREATE" ? <>
        {!categories.length && <p role="status">No categories available. Create a category through its approval workflow first, then refresh.</p>}
        <div className="crm-product-approval-fields">{field("name","Product name *",{required:true,maxLength:200})}{field("sku","SKU *",{required:true,maxLength:64})}{field("brand","Brand *",{required:true,maxLength:120})}
        <label className="crm-form-field"><span>Category *</span><select required value={form.category_id} disabled={busy} onChange={e=>setForm(f=>({...f,category_id:e.target.value}))}><option value="">Select category</option>{categories.map(c=><option key={c.id} value={c.id}>{c.name}{c.active?"":" (Inactive)"}</option>)}</select></label>
        {field("subcategory","Subcategory",{maxLength:120})}<label className="crm-form-field"><span>Proposed status *</span><select value={form.status} disabled={busy} onChange={e=>setForm(f=>({...f,status:e.target.value}))}>{["Draft","Active","Inactive"].map(v=><option key={v}>{v}</option>)}</select></label>
        {field("price","Selling price (₹) *",{required:true,type:"number",min:"0.01",step:"0.01"})}{field("mrp","MRP (₹)",{type:"number",min:"0.01",step:"0.01"})}{field("stock","Opening stock *",{required:true,type:"number",min:0,max:100000,step:1})}</div>
        {target && !target.active && form.status === "Active" && <div className="crm-error-banner">Select an active category or a different proposed status.</div>}
        {area("images","Product image URLs (up to 5)",10244,"One HTTP(S) URL per line; file uploads not supported yet")}{area("short_description","Short description",4000)}{area("specs","Specifications",8000)}<div className="crm-product-approval-fields">{area("highlights","Highlights (one per line, max 20)",6020)}{area("tags","Tags (one per line, max 20)",1620)}</div>
        </> : <>
        <div className="crm-product-change-picker"><label className="crm-form-field"><span>Existing product *</span><select disabled={busy || loadingProduct} value={productId} onChange={e=>{resetProduct();setProductId(e.target.value);setOtp("");}}><option value="">Select from catalogue</option>{products.map(p=><option key={p.id} value={p.id}>{p.name} · {p.sku}</option>)}</select></label><button type="button" className="crm-button crm-button-secondary" disabled={busy || loadingProduct || !productId} onClick={loadProduct}>{loadingProduct?"Loading…":"Load / refresh product"}</button></div>
        {existing && edit && <><div className="crm-product-approval-detail"><strong>{existing.name} · {existing.sku}</strong><p>Current status: {existing.status} · Version: {date(existing.updatedAt)}</p></div>
        {operation === "SET_PRICE" ? <><div className="crm-product-approval-fields"><div className="crm-product-approval-detail"><strong>Current selling price</strong><p>₹{existing.price}</p></div><div className="crm-product-approval-detail"><strong>Current MRP</strong><p>{existing.mrp == null ? "Not set" : `₹${existing.mrp}`}</p></div>{editField("price","Proposed selling price (₹) *",13)}{editField("mrp","Proposed MRP (₹, optional)",13)}</div><p className="crm-approval-security-note">Discount is calculated from the approved selling price and MRP. Leave MRP empty to remove it. Stock and SKU cannot be changed here.</p></> : operation === "SET_STATUS" ? <label className="crm-form-field"><span>Requested status *</span><select value={edit.status} disabled={busy} onChange={e=>setEdit(f=>({...f,status:e.target.value}))}>{["Draft","Active","Inactive"].map(v=><option key={v}>{v}</option>)}</select></label> : <><div className="crm-product-approval-fields">{editField("name","Product name",200)}{editField("brand","Brand",120)}{editField("subcategory","Subcategory",120)}<label className="crm-form-field"><span>Category</span><select value={edit.category_id} disabled={busy} onChange={e=>setEdit(f=>({...f,category_id:e.target.value}))}><option value="">Select category</option>{categories.map(c=><option key={c.id} value={c.id}>{c.name}{c.active?"":" (Inactive)"}</option>)}</select></label></div>{editField("short_description","Description",4000,true)}{editField("specs","Specifications",8000,true)}{editField("images","Image URLs (one per line, up to 5)",10244,true)}<div className="crm-product-approval-fields">{editField("highlights","Highlights (one per line)",6020,true)}{editField("tags","Tags (one per line)",1620,true)}</div><p className="crm-approval-security-note">Price, stock and SKU cannot be changed in this proposal.</p></>}</>}
        </>}
        {proof}<div className="crm-approval-actions"><button className="crm-button crm-button-primary" disabled={busy || !canSubmit || !note.trim() || otp.length!==6} type="submit">{busy?"Submitting…":"Submit for review"}</button></div>
      </form>}
      <div className="crm-approval-queue-heading"><h3>{stage === "MAKER"?"My proposal history":"Awaiting your decision"}</h3>{queue && <span>{queue.count} requests</span>}</div>
      {!queue ? <p role="status">Queue loading or unavailable. Refresh to retry.</p> : !queue.results.length ? <EmptyState title="No proposals" message="Refresh to check for new requests."/> : <div className="crm-table-wrap crm-approval-table-wrap" role="region" aria-label="Product approval queue" tabIndex={0}><table className="crm-table crm-approval-table"><thead><tr><th>Request</th><th>Product / SKU</th><th>Operation / details</th><th>Status / expiry</th><th>Details</th></tr></thead><tbody>{queue.results.map(row=><tr key={row.id} className={selected?.id===row.id?"is-selected":""}><td>#{row.id}<br/>{date(row.created_at)}</td><td><strong>{row.action === "BULK_CREATE" ? `${row.payload.products.length} products` : row.payload.name}</strong><br/>{row.action === "BULK_CREATE" ? "Batch" : row.payload.sku}</td><td>{productActions[row.action] || row.action}{row.action === "CREATE" && <><br/>₹{row.payload.price} · {row.payload.stock} units</>}{row.action === "SET_STATUS" && <><br/>{row.payload.before?.status} → {row.payload.changes?.status}</>}</td><td><StatusBadge status={expired(row, now)?"Expired":row.status.replaceAll("_"," ")}/><br/>{date(row.expires_at)}{row.result_id && <><br/>Product #{row.result_id}</>}</td><td><button type="button" className="crm-button crm-button-secondary" disabled={busy} onClick={()=>{clearDecision();setSelected(row);}}>{stage !== "MAKER" && !expired(row, now) && allowedProductDecisions(stage,row.status).length?"Inspect and decide":"Inspect"}</button></td></tr>)}</tbody></table></div>}
      {queue && <div className="crm-approval-pagination"><button type="button" className="crm-button crm-button-secondary" disabled={busy || page<=1} onClick={()=>{clearDecision();setPage(p=>p-1);}}>Previous</button><span>Page {page} · {queue.count} requests</span><button type="button" className="crm-button crm-button-secondary" disabled={busy || !queue.next} onClick={()=>{clearDecision();setPage(p=>p+1);}}>Next</button></div>}
      {selected && <form className="crm-approval-form crm-approval-decision" onSubmit={save}><div className="crm-approval-panel-heading"><ClipboardCheck size={20}/><div><h3>Proposal #{selected.id} — {selected.action === "BULK_CREATE" ? `${selected.payload.products.length} products` : selected.payload.name}</h3><p>Maker #{selected.maker_id}{selected.reviewer_id ? ` · Reviewer #${selected.reviewer_id}` : ""}{selected.approver_id ? ` · Approver #${selected.approver_id}` : ""}</p></div></div><Evidence row={selected}/>{stage !== "MAKER" && !expired(selected, now) && allowedProductDecisions(stage,selected.status).length>0 && <><label className="crm-form-field"><span>Decision *</span><select required value={decision} disabled={busy} onChange={e=>setDecision(e.target.value)}><option value="">Choose decision</option>{allowedProductDecisions(stage,selected.status).map(v=><option value={v} key={v}>{labels[v]}</option>)}</select></label>{proof}</>}<div className="crm-approval-actions"><button className="crm-button crm-button-secondary" type="button" disabled={busy} onClick={clearDecision}>Close details</button>{stage !== "MAKER" && !expired(selected, now) && allowedProductDecisions(stage,selected.status).length>0 && <button className={`crm-button crm-button-primary${decision==="reject"?" crm-approval-reject":""}`} type="submit" disabled={busy || !decision || !note.trim() || otp.length!==6}>{busy?"Processing…":labels[decision]||"Submit decision"}</button>}</div></form>}
    </div>
  </SectionCard>;
}
