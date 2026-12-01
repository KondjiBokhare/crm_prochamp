import { Link } from "react-router-dom";
import OrderTimeline from "./OrderTimeline";
import OrderItemReview from "./OrderItemReview";

function OrderCard({ order, onResumePayment, paymentBusy }) {
  return (
    <article className="order-card">
      <div className="order-card-header">
        <div>
          <h3>
            Order ID: {order.id}
          </h3>

          <p>
            Placed on {order.date} &nbsp; | &nbsp;
            {order.items.length} item
            {order.items.length > 1 ? "s" : ""}
          </p>
        </div>

        <div className="order-total">
          <span>Total Amount</span>
          <strong>
            ₹{order.total.toLocaleString("en-IN")}
          </strong>
        </div>

        <span className={`order-status ${order.statusClass}`}>
          {order.status}
        </span>

        <Link
          to={`/order-confirmation?orderId=${encodeURIComponent(order.id)}`}
          className="order-action-button"
        >
          View Details
        </Link>

        {onResumePayment && <button type="button" className="order-action-button" onClick={onResumePayment} disabled={paymentBusy}>{paymentBusy ? 'Checking…' : 'Resume / check test payment'}</button>}
        {order.action && (
          <button className={`order-action-button ${order.actionClass}`}>
            {order.action}
          </button>
        )}
      </div>

      <div className="order-card-body">
        <div className="order-products">
          {order.items.map((item) => (
            <div className="order-product" key={item.id}>
              <div className="order-product-image">
                <img src={item.image} alt={item.name} />
              </div>

              <div>
                <h4>{item.name}</h4>
                <p>{item.specs}</p>
                <strong>
                  ₹{item.price.toLocaleString("en-IN")}
                </strong>
                <span>Qty: {item.quantity}</span>
                <OrderItemReview order={order} item={item} />
              </div>
            </div>
          ))}
        </div>

        {order.refundState && <p className="order-delivery-message">{order.refundState === "PROCESSED" ? "Test refund processed. Order cancelled." : order.refundState === "REVIEW" ? "Refund requires support review. Please contact support." : "Refund authorized; order on hold until gateway confirmation."}</p>}
        {order.status === "Pending" && <p className="order-delivery-message">Payment pending; order not confirmed.</p>}
        {order.status !== "Cancelled" && order.status !== "Pending" && (
          <div className="order-tracking">
            <OrderTimeline currentStep={order.currentStep} />

            <p className="order-delivery-message">
              {order.deliveryMessage}
            </p>
          </div>
        )}

        {order.status === "Cancelled" && (
          <div className="cancelled-order-box">
            <strong>Order Cancelled</strong>
            <p>{order.deliveryMessage}</p>
          </div>
        )}
      </div>
    </article>
  );
}

export default OrderCard;