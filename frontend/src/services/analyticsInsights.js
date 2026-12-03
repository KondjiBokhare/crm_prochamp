// Derive rates only from known server aggregates; never invent counts.
function count(value) {
  return Number.isSafeInteger(value) && value >= 0 ? value : null;
}
export function orderOutcomeInsights(data) {
  const total=count(data?.totalOrders), delivered=count(data?.deliveredOrders), cancelled=count(data?.cancelledOrders);
  if (total===null || delivered===null || cancelled===null || delivered+cancelled>total) return null;
  return [['Delivered',delivered],['Cancelled',cancelled],['Other order statuses',total-delivered-cancelled]].map(([label,value])=>({label,value,percent:total?100*value/total:null}));
}
export function customerMixInsights(data) {
  const total=count(data?.totalCustomers), active=count(data?.activeCustomers);
  if (total===null||active===null||active>total) return null;
  return [['Active customers',active],['Inactive customers',total-active]].map(([label,value])=>({label,value,percent:total?100*value/total:null}));
}
