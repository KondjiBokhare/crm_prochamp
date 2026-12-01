// Store only a hashed intent and its UUID in this browser tab; no address or email
// is stored here. A lost response can be retried after reload with the same key.
const addressFields = ['name','phone','line','city','type','line2','state','postal_code','country'];
export function checkoutPayload({items, address, paymentMethod, appliedCoupon, expectedTotal}) {
  if (!['Cash on Delivery','UPI','Credit / Debit Card'].includes(paymentMethod)) throw new Error('Invalid payment method.');
  if (!Number.isFinite(expectedTotal) || expectedTotal < 0) throw new Error('Invalid order total.');
  const lines = items.map(item => ({id: Number(item.id), quantity: Number(item.quantity ?? 1)})).sort((a,b)=>a.id-b.id);
  if (!lines.length || lines.length > 50 || new Set(lines.map(x=>x.id)).size !== lines.length || lines.some(x=>!Number.isSafeInteger(x.id)||x.id<1||!Number.isInteger(x.quantity)||x.quantity<1||x.quantity>100)) throw new Error('Invalid checkout items.');
  return {items: lines, address: Object.fromEntries(addressFields.map(field=>[field,String(address?.[field] ?? (field==='type'?'Home':'')).trim()])), payment_method: paymentMethod, coupon_code: String(appliedCoupon?.code || '').trim().toUpperCase(), expected_total: expectedTotal.toFixed(2)};
}
export async function checkoutIdentity(payload, accountEmail, storage = globalThis.sessionStorage, crypto = globalThis.crypto) {
  if (!accountEmail || !storage || !crypto?.subtle || !crypto?.randomUUID) throw new Error('Secure checkout requires a signed-in account and a secure browser session.');
  const bytes = new TextEncoder().encode(JSON.stringify([accountEmail.trim().toLowerCase(),payload]));
  const digest = await crypto.subtle.digest('SHA-256',bytes);
  const name = 'techgear:checkout:v1:'+Array.from(new Uint8Array(digest),b=>b.toString(16).padStart(2,'0')).join('');
  let key = storage.getItem(name);
  if (!key) { key = crypto.randomUUID(); storage.setItem(name,key); }
  if (!/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(key)) throw new Error('Invalid checkout session identity.');
  return {key, complete(){ storage.removeItem(name); }};
}
