const BASE='/api/crm/approvals/orders/';
export const FULFILLMENT_ACTION='AUTHORIZE_FULFILLMENT';
export const CANCEL_ACTION='CANCEL_UNPACKED_COD';
export const REFUND_ACTION='CANCEL_UNPACKED_PAID';
export const PACKED_CANCEL_ACTION='CANCEL_PACKED_COD';
export const PACKED_REFUND_ACTION='CANCEL_PACKED_PAID';
export const isPackedAction=action=>[PACKED_CANCEL_ACTION,PACKED_REFUND_ACTION].includes(action);
export const isRefundAction=action=>[REFUND_ACTION,PACKED_REFUND_ACTION].includes(action);
export const isCancellationAction=action=>[CANCEL_ACTION,REFUND_ACTION,PACKED_CANCEL_ACTION,PACKED_REFUND_ACTION].includes(action);
const STAGES=['MAKER','REVIEWER','APPROVER'];
export async function readFulfillmentPolicy(request){
  const data=await request(`${BASE}capabilities/`);
  if(typeof data?.enabled!=='boolean'||!(data.stage===null||STAGES.includes(data.stage))||(!data.enabled&&data.stage!==null)||(data.refund_enabled!==undefined&&typeof data.refund_enabled!=='boolean'))throw new Error('Fulfillment policy unavailable.');
  return data;
}
function pageResponse(data){if(!Array.isArray(data?.results)||!Number.isSafeInteger(data.count)||data.count<0)throw new Error('Invalid fulfillment response.');return data;}
export async function listFulfillmentTargets(request,search='',page=1,action=FULFILLMENT_ACTION){if(!(action===FULFILLMENT_ACTION||isCancellationAction(action)))throw new Error('Unknown order operation.');const params=new URLSearchParams({search,page:String(page)});if(action!==FULFILLMENT_ACTION)params.set('action',action);return pageResponse(await request(`${BASE}targets/?${params}`));}
export async function listFulfillmentApprovals(request,page=1){return pageResponse(await request(`${BASE}?page=${page}`));}
export function orderApprovalAction(target){if(isCancellationAction(target?.action))return target.action;if(target?.action==null||target.action===FULFILLMENT_ACTION)return FULFILLMENT_ACTION;throw new Error('Unknown order operation.');}
export function fulfillmentPayload(target,warehouse={}){
  const action=orderApprovalAction(target);
  const validTransition=isCancellationAction(action)?['CONFIRMED','PROCESSING'].includes(target?.before)&&target.after==='CANCELLED'&&Number.isSafeInteger(target.restore_units)&&target.restore_units>0:target?.before==='CONFIRMED'&&target.after==='PROCESSING';
  if(isRefundAction(action)&&(!Number.isSafeInteger(target.refund_amount_paise)||target.refund_amount_paise<100||target.refund_amount_paise>10000000))throw new Error('Invalid refund evidence.');
  if(!Number.isSafeInteger(target?.order_id)||target.order_id<=0||typeof target.expected_updated_at!=='string'||!Number.isFinite(Date.parse(target.expected_updated_at))||typeof target.fingerprint!=='string'||! /^[0-9a-f]{64}$/.test(target.fingerprint)||!validTransition||target.allocation_state!=='COMMITTED')throw new Error('Choose a current eligible allocated order.');
  const payload={order_id:target.order_id,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint};
  if(isPackedAction(action)){
    const ref=typeof warehouse.reference==='string'?warehouse.reference.trim():'';
    if(target.before!=='PROCESSING'||!Number.isSafeInteger(target.shipment_id)||target.shipment_id<=0||ref.length<3||ref.length>120||warehouse.saleable!==true)throw new Error('Confirm all items were unpacked, inspected and are saleable; enter a warehouse reference.');
    Object.assign(payload,{warehouse_reference:ref,all_items_saleable:true});
  }
  return payload;
}
export function submitFulfillment(request,target,reason,otp,key,warehouse){return request(BASE,{method:'POST',body:{action:orderApprovalAction(target),payload:fulfillmentPayload(target,warehouse),reason:reason.trim()},actionOtp:otp,idempotencyKey:key});}
export function fulfillmentDecisions(stage,status){return stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];}
export function decideFulfillment(request,row,stage,decision,note,otp,key){
  if(!Number.isSafeInteger(row?.id)||row.id<=0||!fulfillmentDecisions(stage,row.status).includes(decision))throw new Error('Decision not allowed for this stage.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
