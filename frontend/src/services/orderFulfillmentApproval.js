const BASE='/api/crm/approvals/orders/';
export const FULFILLMENT_ACTION='AUTHORIZE_FULFILLMENT';
export const CANCEL_ACTION='CANCEL_UNPACKED_COD';
const STAGES=['MAKER','REVIEWER','APPROVER'];
export async function readFulfillmentPolicy(request){
  const data=await request(`${BASE}capabilities/`);
  if(typeof data?.enabled!=='boolean'||!(data.stage===null||STAGES.includes(data.stage))||(!data.enabled&&data.stage!==null))throw new Error('Fulfillment policy unavailable.');
  return data;
}
function pageResponse(data){if(!Array.isArray(data?.results)||!Number.isSafeInteger(data.count)||data.count<0)throw new Error('Invalid fulfillment response.');return data;}
export async function listFulfillmentTargets(request,search='',page=1,action=FULFILLMENT_ACTION){if(![FULFILLMENT_ACTION,CANCEL_ACTION].includes(action))throw new Error('Unknown order operation.');const params=new URLSearchParams({search,page:String(page)});if(action===CANCEL_ACTION)params.set('action',action);return pageResponse(await request(`${BASE}targets/?${params}`));}
export async function listFulfillmentApprovals(request,page=1){return pageResponse(await request(`${BASE}?page=${page}`));}
export function orderApprovalAction(target){if(target?.action===CANCEL_ACTION)return CANCEL_ACTION;if(target?.action==null||target.action===FULFILLMENT_ACTION)return FULFILLMENT_ACTION;throw new Error('Unknown order operation.');}
export function fulfillmentPayload(target){
  const action=orderApprovalAction(target);
  const validTransition=action===CANCEL_ACTION?['CONFIRMED','PROCESSING'].includes(target?.before)&&target.after==='CANCELLED'&&Number.isSafeInteger(target.restore_units)&&target.restore_units>0:target?.before==='CONFIRMED'&&target.after==='PROCESSING';
  if(!Number.isSafeInteger(target?.order_id)||target.order_id<=0||typeof target.expected_updated_at!=='string'||!Number.isFinite(Date.parse(target.expected_updated_at))||typeof target.fingerprint!=='string'||! /^[0-9a-f]{64}$/.test(target.fingerprint)||!validTransition||target.allocation_state!=='COMMITTED')throw new Error('Choose a current eligible allocated order.');
  return {order_id:target.order_id,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint};
}
export function submitFulfillment(request,target,reason,otp,key){return request(BASE,{method:'POST',body:{action:orderApprovalAction(target),payload:fulfillmentPayload(target),reason:reason.trim()},actionOtp:otp,idempotencyKey:key});}
export function fulfillmentDecisions(stage,status){return stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];}
export function decideFulfillment(request,row,stage,decision,note,otp,key){
  if(!Number.isSafeInteger(row?.id)||row.id<=0||!fulfillmentDecisions(stage,row.status).includes(decision))throw new Error('Decision not allowed for this stage.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
