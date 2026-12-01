// Only show consistent, server-owned shipment states. No carrier link or external tracking request.
export function customerShipmentSummary(orderStatus, shipment){
  if(!shipment||typeof shipment.carrier!=='string'||typeof shipment.tracking_number!=='string')return null;
  const messages={IN_TRANSIT:'Your order is in transit.',OUT_FOR_DELIVERY:'Your order is out for delivery.',EXCEPTION:'A delivery exception has been recorded. Contact support for assistance.',DELIVERED:'Your order has been delivered.'};
  const status=shipment.status;
  if(!Object.hasOwn(messages,status)||(status==='DELIVERED'?orderStatus!=='DELIVERED':orderStatus!=='SHIPPED'))return null;
  return {status,message:`${messages[status]} Carrier: ${shipment.carrier}. Tracking: ${shipment.tracking_number}.`};
}
