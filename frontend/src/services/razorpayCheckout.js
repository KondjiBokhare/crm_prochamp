const URL = 'https://checkout.razorpay.com/v1/checkout.js';
let loading;
export function loadRazorpay() {
  if (typeof globalThis.Razorpay === 'function') return Promise.resolve(globalThis.Razorpay);
  if (!loading) loading = new Promise((resolve, reject) => {
    const script = document.createElement('script');
    script.src = URL;
    script.async = true;
    const timer = setTimeout(() => { script.remove(); reject(new Error('Razorpay script timed out. Resume from My Orders.')); }, 15000);
    script.onload = () => { clearTimeout(timer); typeof globalThis.Razorpay === 'function' ? resolve(globalThis.Razorpay) : reject(new Error('Razorpay did not initialize.')); };
    script.onerror = () => { clearTimeout(timer); script.remove(); reject(new Error('Could not load Razorpay. Resume from My Orders.')); };
    document.head.appendChild(script);
  }).catch(error => { loading = undefined; throw error; });
  return loading;
}
export function checkoutOptions(config) {
  if (!/^rzp_test_[A-Za-z0-9]+$/.test(config?.key || '') || !/^order_[A-Za-z0-9]{1,64}$/.test(config?.order_id || '') || config.currency !== 'INR' || !Number.isSafeInteger(config.amount) || config.amount < 100 || config.amount > 10000000) throw new Error('Invalid test gateway configuration.');
  return {key:config.key, order_id:config.order_id, amount:config.amount, currency:'INR', name:'TechGear — TEST MODE', description:'Test payment only. Do not use real credentials.'};
}
export function verificationPayload(result, expectedOrder) {
  if (result?.razorpay_order_id !== expectedOrder || !/^pay_[A-Za-z0-9]{1,64}$/.test(result?.razorpay_payment_id || '') || !/^[a-f0-9]{64}$/.test(result?.razorpay_signature || '')) throw new Error('Invalid checkout response. Check payment status in My Orders.');
  return {razorpay_order_id:expectedOrder,razorpay_payment_id:result.razorpay_payment_id,razorpay_signature:result.razorpay_signature};
}
export async function completeTestPayment(orderNumber, request, loader=loadRazorpay) {
  const path = `/api/storefront/account/orders/${encodeURIComponent(orderNumber)}/payment/`;
  const started = await request(path+'start/',{method:'POST',body:{}});
  if (started?.paid === true && started.order?.status === 'CONFIRMED') return started.order;
  const options = checkoutOptions(started?.checkout);
  const checked = await request(path+'reconcile/',{method:'POST',body:{}});
  if (checked?.paid === true && checked.order?.status === 'CONFIRMED') return checked.order;
  if (checked?.paid !== false) throw new Error('Payment state uncertain. Check My Orders.');
  const Razorpay = await loader();
  return new Promise((resolve,reject) => {
    let verifying = false;
    const instance = new Razorpay({...options,handler: async result => {
      if(verifying) return;
      verifying = true;
      try {
        const order = await request(path+'verify/',{method:'POST',body:verificationPayload(result,options.order_id)});
        if(order?.status !== 'CONFIRMED' || order?.crm_data?.paymentStatus !== 'Paid — Razorpay Test Mode') throw new Error('Payment is not confirmed. Check My Orders.');
        resolve(order);
      } catch(error) { reject(error); }
    },modal:{ondismiss:()=>{if(!verifying) reject(new Error('Checkout closed. Resume or check payment in My Orders; stock remains reserved.'));}}});
    instance.open();
  });
}
