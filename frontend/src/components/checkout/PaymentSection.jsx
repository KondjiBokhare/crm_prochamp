import { CreditCard, Smartphone, WalletCards } from "lucide-react";
import { storefrontOrdersApiEnabled } from "../../services/storefrontOrderApiService";

const paymentMethods = [
  { id: "upi", value: "UPI", label: "UPI", description: "Google Pay, PhonePe, Paytm and more", icon: Smartphone },
  { id: "card", value: "Credit / Debit Card", label: "Credit / Debit Card", description: "Demo selection only; no card data is collected", icon: CreditCard },
  { id: "cod", value: "Cash on Delivery", label: "Cash on Delivery", description: "Demo selection; no courier is booked", icon: WalletCards },
];

function PaymentSection({ selectedMethod = "Cash on Delivery", onChange, onlineEnabled = false, disabled = false, demoMode = false }) {
  return (
    <section className="checkout-section">
      <div className="checkout-section-header"><div><span className="checkout-step">3</span><div><h2>Payment Method</h2><p>{storefrontOrdersApiEnabled ? demoMode ? "Demo storefront — synthetic orders only. Do not enter real payment or delivery details." : onlineEnabled ? "Test Mode — no real money charged. Use Razorpay test details only." : "Cash on delivery is available for local checkout testing. Online payment is disabled." : "Demo only — no real payment is taken."}</p></div></div></div>
      <div className="payment-methods">
        {paymentMethods.map(({ value, label, description, icon: Icon }) => <button type="button" key={value} disabled={disabled || (storefrontOrdersApiEnabled && !onlineEnabled && value !== "Cash on Delivery")} aria-pressed={selectedMethod === value} className={`payment-method ${selectedMethod === value ? "selected" : ""}`} onClick={() => onChange(value)}>
          <span className="payment-radio"><span className={selectedMethod === value ? "payment-radio-dot" : ""}/></span>
          <span className="payment-icon"><Icon size={20}/></span>
          <span className="payment-text"><strong>{label}</strong><small>{storefrontOrdersApiEnabled ? value === "Cash on Delivery" ? "Pay on delivery; stock allocated after order submission" : onlineEnabled ? "Razorpay hosted test checkout; available methods shown by gateway" : "Online payment unavailable" : description}</small></span>
        </button>)}
      </div>
    </section>
  );
}

export default PaymentSection;
