import { CheckCircle2, Clock3, CircleX, PackageCheck } from "lucide-react";
import { formatINR } from "../../utils/pricing";

function OrderSuccess({ order }) {
  const orderId = order?.id || "—";
  const unpaid = order?.backendStatus === "PENDING";
  const cancelled = order?.backendStatus === "CANCELLED";
  const demo = order?.demoOnly || !order?.serverBacked;
  const label = cancelled ? "ORDER CANCELLED" : unpaid ? "AWAITING PAYMENT" : demo ? "DEMO ORDER RECORD" : "ORDER REQUEST SAVED";
  const itemCount = (order?.items || []).reduce((sum, item) => sum + Math.max(1, Number(item.quantity) || 1), 0);
  return (
    <section className="order-success">
      <div className="order-success-icon">{cancelled ? <CircleX size={48}/> : unpaid ? <Clock3 size={48}/> : <CheckCircle2 size={48}/>}</div>
      <span className="order-success-label">{label}</span>
      <h1>{cancelled ? "This order was cancelled" : unpaid ? "Your reservation is unpaid" : demo ? "Demo order record" : "Your order request is saved"}</h1>
      <p>{order?.serverBacked ? "Your order record contains " : "Your demo order contains "}{itemCount} item{itemCount === 1 ? "" : "s"} with a total payable of <strong>{formatINR(order?.total)}</strong>. Payment status: {order?.paymentStatus || "Not processed"}. No courier was booked by checkout.</p>
      <div className="order-id-box"><span>Order ID</span><strong>{orderId}</strong></div>
      <div className="order-success-note"><PackageCheck size={18} /><span>{order?.serverBacked ? "Your order and product snapshot are saved in Django." : "Your confirmation lists the products and total saved from this demo checkout."}</span></div>
    </section>
  );
}

export default OrderSuccess;
