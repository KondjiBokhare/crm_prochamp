const BASE='/api/crm/approvals/orders/';
const STAGES=['MAKER','REVIEWER','APPROVER'];
export async function readFulfillmentPolicy(request){
  const data=await request(`${BASE}capabilities/`);
  if(typeof data?.enabled!=='boolean'||!(data.stage===null||STAGES.includes(data.stage))||(!data.enabled&&data.stage!==null))throw new Error('Fulfillment policy unavailable.');
  return data;
}
function pageResponse(data){if(!Array.isArray(data?.results)||!Number.isSafeInteger(data.count)||data.count<0)throw new Error('Invalid fulfillment response.');return data;}
export async function listFulfillmentTargets(request,search='',page=1){return pageResponse(await request(`${BASE}targets/?${new URLSearchParams({search,page:String(page)})}`));}
export async function listFulfillmentApprovals(request,page=1){return pageResponse(await request(`${BASE}?page=${page}`));}
export function fulfillmentPayload(target){
  if(!Number.isSafeInteger(target?.order_id)||target.order_id<=0||typeof target.expected_updated_at!=='string'||!Number.isFinite(Date.parse(target.expected_updated_at))||typeof target.fingerprint!=='string'||! /^[0-9a-f]{64}$/.test(target.fingerprint)||target.before!=='CONFIRMED'||target.after!=='PROCESSING'||target.allocation_state!=='COMMITTED')throw new Error('Choose a current confirmed allocated order.');
  return {order_id:target.order_id,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint};
}
export function submitFulfillment(request,target,reason,otp,key){return request(BASE,{method:'POST',body:{action:'AUTHORIZE_FULFILLMENT',payload:fulfillmentPayload(target),reason:reason.trim()},actionOtp:otp,idempotencyKey:key});}
export function fulfillmentDecisions(stage,status){return stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];}
export function decideFulfillment(request,row,stage,decision,note,otp,key){
  if(!Number.isSafeInteger(row?.id)||row.id<=0||!fulfillmentDecisions(stage,row.status).includes(decision))throw new Error('Decision not allowed for this stage.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
