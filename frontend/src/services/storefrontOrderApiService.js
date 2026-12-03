import { completeTestPayment } from "./razorpayCheckout";
import { checkoutPayload, checkoutIdentity } from "./checkoutRequest";
import { customerShipmentSummary } from "./customerShipmentSummary";
import { getDemoOrders } from "./demoOrderService";

const configuredOrdersMode = String(import.meta.env.VITE_STOREFRONT_ORDERS_MODE || "").trim().toLowerCase();
const storefrontAccountApiEnabled = String(import.meta.env.VITE_STOREFRONT_ACCOUNT_MODE || "").trim().toLowerCase() === "api";
export const storefrontOrdersApiEnabled = configuredOrdersMode
  ? configuredOrdersMode === "api"
  : storefrontAccountApiEnabled;
const ORDERS_PATH = "/api/storefront/account/orders/";
const LEGACY_IMPORT_PATH = `${ORDERS_PATH}import-legacy/`;

function requireRequest(authenticatedRequest) {
  if (!storefrontOrdersApiEnabled) throw new Error("Storefront Orders API mode is disabled. Set VITE_STOREFRONT_ORDERS_MODE=api and restart Vite.");
  if (typeof authenticatedRequest !== "function") throw new Error("Sign in with your registered customer account before placing or viewing orders.");
  return authenticatedRequest;
}

function listPayload(payload) {
  if (Array.isArray(payload)) return payload;
  if (Array.isArray(payload?.results)) return payload.results;
  if (Array.isArray(payload?.items)) return payload.items;
  return [];
}

function statusLabel(value) {
  const key = String(value || "PROCESSING").toUpperCase();
  return ({ PENDING: "Pending", CONFIRMED: "Confirmed", PROCESSING: "Processing", SHIPPED: "Shipped", DELIVERED: "Delivered", CANCELLED: "Cancelled", REFUNDED: "Refunded" })[key] || "Processing";
}

export function mapStorefrontOrder(raw = {}) {
  const details =
  raw.crm_data && typeof raw.crm_data === "object"
    ? raw.crm_data
    : raw.storefront_data && typeof raw.storefront_data === "object"
      ? raw.storefront_data
      : {};
  const amount = Number(raw.amount ?? details.total ?? 0);
  const shipment = customerShipmentSummary(raw.status, raw.shipment);
  return {
    id: String(raw.order_number || raw.id || ""),
    apiId: raw.id,
    orderNumber: String(raw.order_number || ""),
    customerId: raw.customer ?? null,
    customerName: raw.customer_name || "Customer",
    customerEmail: raw.customer_email || "",
    createdAt: raw.order_date || raw.created_at || "",
    date: raw.order_date || raw.created_at || "",
    total: Number.isFinite(amount) ? amount : 0,
    fulfillmentStatus: statusLabel(raw.status),
    backendStatus: String(raw.status || "PROCESSING").toUpperCase(),
    paymentMethod: details.paymentMethod || "—",
    refundState: raw.refund_state || null,
    paymentStatus: details.paymentStatus || "Not processed — no payment gateway connected",
    address: details.address && typeof details.address === "object" ? details.address : {},
    items: Array.isArray(details.items) ? details.items : [],
    subtotal: Number(details.subtotal ?? amount) || 0,
    discount: Number(details.discount) || 0,
    couponDiscount: Number(details.couponDiscount) || 0,
    couponCode: details.couponCode || "",
    delivery: Number(details.delivery) || 0,
    replacementOrder: details.source === "secure-replacement-v1",
    originalOrderNumber: details.originalOrderNumber || null,
    demoOnly: Boolean(details.demoOnly),
    legacyImported: Boolean(details.legacyImported),
    shipmentStatus: shipment?.status || null,
    deliveryMessage: shipment?.message || (details.demoOnly ? "Imported browser demo order — no payment or shipment was processed." : (details.source === "secure-checkout-v1" || details.source === "secure-replacement-v1") ? "Stock allocation recorded. No courier has been booked." : "Legacy order — payment and stock history require reconciliation."),
    statusHistory: Array.isArray(details.statusHistory) ? details.statusHistory : [],
    source: "django-api",
    serverBacked: true,
    updatedAt: raw.updated_at || null,
  };
}

export async function getStorefrontOrders(authenticatedRequest) {
  const request = requireRequest(authenticatedRequest);
  return listPayload(await request(ORDERS_PATH, { method: "GET" })).map(mapStorefrontOrder);
}

export async function getStorefrontOrderById(orderNumber, authenticatedRequest) {
  const request = requireRequest(authenticatedRequest);
  if (!orderNumber) return null;
  const raw = await request(`${ORDERS_PATH}${encodeURIComponent(orderNumber)}/`, { method: "GET" });
  return raw ? mapStorefrontOrder(raw) : null;
}

export async function createStorefrontOrder(input, authenticatedRequest) {
  const request = requireRequest(authenticatedRequest);
  const body = checkoutPayload(input);
  const identity = await checkoutIdentity(body, input.customerEmail);
  const payload = await request(ORDERS_PATH, { method: "POST", body, idempotencyKey: identity.key });
  let order = mapStorefrontOrder(payload);
  if (!order.id) throw new Error("Order response could not be verified. Retry the same checkout.");
  if (body.payment_method !== 'Cash on Delivery') {
    if (order.backendStatus === 'PENDING' && order.paymentStatus === 'Unpaid — Razorpay test reservation') {
      try { order = mapStorefrontOrder(await completeTestPayment(order.id, request)); }
      catch (error) { throw new Error(`${error.message} Order ${order.id}: resume from My Orders, not a new checkout.`, { cause: error }); }
    }
    if (order.backendStatus !== 'CONFIRMED' || order.paymentStatus !== 'Paid — Razorpay Test Mode') throw new Error(`Payment not confirmed for ${order.id}. Check My Orders.`);
  }
  identity.complete();
  return order;
}

export async function importLegacyDemoOrders(authenticatedRequest, email = "") {
  const request = requireRequest(authenticatedRequest);
  const targetEmail = String(email || "").trim().toLowerCase();
  if (!targetEmail) return { created: 0, duplicates: 0, skipped: 0 };
  // Only migrate local orders explicitly attached to the currently authenticated account.
  const legacy = getDemoOrders().filter((order) => String(order.customerEmail || "").trim().toLowerCase() === targetEmail);
  if (!legacy.length) return { created: 0, duplicates: 0, skipped: 0 };
  return request(LEGACY_IMPORT_PATH, { method: "POST", body: { orders: legacy } });
}
