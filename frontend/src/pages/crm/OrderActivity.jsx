import { useMemo, useState } from "react";
import { useApprovalResource } from "../../hooks/useApprovalResource";
import { MessageSquareText, RefreshCw } from "lucide-react";
import { useAuth } from "../../context/AuthContext";
import { getOrderManagementOrders, crmOrderActivityMode } from "../../services/crmService";
import { createOrderActivity, getOrderActivity } from "../../services/crmOrderOperationsApiService";
import { EmptyState, PageHeader, SectionCard, StatusBadge } from "../../components/crm/CrmUI";

const label = (value) => String(value || "—").replaceAll("_", " ");
const dateLabel = (value) => value ? new Date(value).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" }) : "—";

export default function OrderActivity() {
  const { user, authenticatedRequest } = useAuth();
  const [chosenOrderId, setOrderId] = useState("");
  const [eventType, setEventType] = useState("NOTE"), [message, setMessage] = useState(""), [typeFilter, setTypeFilter] = useState("All");
  const [saving, setSaving] = useState(false), [writeError, setError] = useState(""), [notice, setNotice] = useState(""), [reloadToken, setReloadToken] = useState(0);
  const apiMode = crmOrderActivityMode === "api";
  const ordersKey = useMemo(()=>({enabled:apiMode,args:[{},authenticatedRequest],scope:[user]}),[apiMode,authenticatedRequest,user]);
  const {data:orderRows,error:ordersError} = useApprovalResource(getOrderManagementOrders,ordersKey,undefined,"Could not load orders.");
  const orders = (orderRows??[]).filter(row=>row.apiId);
  const loadingOrders = apiMode && orderRows===null && !ordersError;
  const orderId = orders.some(row=>String(row.apiId)===chosenOrderId)?chosenOrderId:String(orders[0]?.apiId||"");
  const eventsKey = useMemo(()=>({enabled:apiMode&&Boolean(orderId),args:[{orderId:Number(orderId),eventType:typeFilter},authenticatedRequest],scope:[user,reloadToken]}),[apiMode,orderId,typeFilter,authenticatedRequest,user,reloadToken]);
  const {data:eventRows,error:eventsError} = useApprovalResource(getOrderActivity,eventsKey,undefined,"Could not load order activity.");
  const events = eventRows??[];
  const loadingEvents = eventsKey.enabled && eventRows===null && !eventsError;
  const error = writeError||ordersError||eventsError;
  const selectedOrder = orders.find(order=>String(order.apiId)===orderId);
  async function submit(event) {
    event.preventDefault(); if (!apiMode || saving) return; setError(""); setNotice(""); setSaving(true);
    try {
      if (!orderId) throw new Error("Choose an order first.");
      await createOrderActivity({ orderId: Number(orderId), eventType, message }, authenticatedRequest);
      setMessage(""); setNotice("Order activity saved to Django."); setReloadToken((value) => value + 1);
    } catch (err) { setError(err?.message || "Could not save order activity."); }
    finally { setSaving(false); }
  }

  return <div className="crm-page">
    <PageHeader title="Order Activity Timeline" description="Review recorded order events and append internal notes or contact records. Order, shipment and return changes must be made in their respective approval workspaces." action={<button type="button" className="crm-button crm-button-secondary crm-button-small" onClick={() => setReloadToken((value) => value + 1)}><RefreshCw size={13}/> Refresh timeline</button>} />
    {crmOrderActivityMode !== "api" && <div className="crm-demo-notice">API mode is not enabled. Add VITE_CRM_ORDER_ACTIVITY_MODE=api to frontend/.env.local and restart Vite.</div>}
    {notice && <div className="crm-success-banner" role="status">{notice}</div>}{error && <div className="crm-error-banner" role="alert">{error}</div>}
    <SectionCard title="Choose order" subtitle="Timeline is scoped to the selected order in your organization.">
      <div className="crm-form-grid"><label className="crm-form-field"><span>Order *</span><select value={orderId} onChange={(event) => {setOrderId(event.target.value);setMessage("");setNotice("");setError("");}} disabled={loadingOrders||saving}><option value="">Select order</option>{orders.map((order) => <option key={order.apiId} value={order.apiId}>{order.orderNumber || order.id} · {order.customerName}</option>)}</select></label><label className="crm-form-field"><span>Filter events</span><select value={typeFilter} onChange={(event) => setTypeFilter(event.target.value)}><option>All</option><option value="NOTE">Internal note</option><option value="CUSTOMER_CONTACT">Customer contact</option><option value="SHIPMENT">Shipment update</option><option value="RETURN">Return update</option><option value="STATUS">Order status</option></select></label></div>
      {selectedOrder && <p className="crm-footnote">Selected: <strong>{selectedOrder.orderNumber || selectedOrder.id}</strong> · {selectedOrder.customerName} · ₹{selectedOrder.total.toLocaleString("en-IN")}</p>}
    </SectionCard>
    <SectionCard title="Add timeline entry" subtitle="Use an internal note for operational context or customer contact to log a call/email without implying a message was sent.">
      <form className="crm-form" onSubmit={submit}><div className="crm-form-grid"><label className="crm-form-field"><span>Event type</span><select value={eventType} onChange={(event) => setEventType(event.target.value)}><option value="NOTE">Internal note</option><option value="CUSTOMER_CONTACT">Customer contact</option></select></label><label className="crm-form-field crm-comm-span-two"><span>Message *</span><textarea maxLength={2000} rows={3} required value={message} onChange={(event) => setMessage(event.target.value)} placeholder="Add order note or contact summary…"/></label></div><div className="crm-form-actions"><button className="crm-button crm-button-primary" type="submit" disabled={!apiMode || saving || loadingOrders || !orderId}><MessageSquareText size={14}/>{saving ? "Saving…" : "Add activity"}</button></div></form>
    </SectionCard>
    <SectionCard title="Activity history" subtitle={`${events.length} events for ${selectedOrder?.orderNumber || "selected order"}. Shipment and return API updates appear here automatically.`}>
      {loadingEvents ? <div className="crm-loading">Loading timeline…</div> : events.length === 0 ? <EmptyState title="No activity recorded yet" message="Shipment and return updates will create events automatically. You can also add an internal note above."/> : <div className="crm-table-wrap"><table className="crm-table"><thead><tr><th>When</th><th>Event</th><th>Message</th><th>Actor</th><th>Details</th></tr></thead><tbody>{events.map((event) => <tr key={event.id}><td>{dateLabel(event.createdAt)}</td><td><StatusBadge status={label(event.eventType)}/></td><td>{event.message}</td><td>{event.actorEmail}</td><td>{event.metadata && Object.keys(event.metadata).length ? Object.entries(event.metadata).map(([key, value]) => `${label(key)}: ${String(value)}`).join(" · ") : "—"}</td></tr>)}</tbody></table></div>}
    </SectionCard>
  </div>;
}
