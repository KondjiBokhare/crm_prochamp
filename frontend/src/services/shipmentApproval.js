const BASE='/api/crm/approvals/shipments/';
const STAGES=['MAKER','REVIEWER','APPROVER'];
export const PACK='CONFIRM_PACKING', DISPATCH='CONFIRM_DISPATCH';
export async function readShipmentPolicy(request){
  const d=await request(`${BASE}capabilities/`);
  if(typeof d?.enabled!=='boolean'||!(d.stage===null||STAGES.includes(d.stage))||(!d.enabled&&d.stage!==null))throw new Error('Shipment approval policy unavailable.');
  return d;
}
function pageResponse(d){if(!Array.isArray(d?.results)||!Number.isSafeInteger(d.count)||d.count<0)throw new Error('Invalid shipment response.');return d;}
export async function listShipmentTargets(request,search='',page=1){return pageResponse(await request(`${BASE}targets/?${new URLSearchParams({search,page:String(page)})}`));}
export async function listShipmentApprovals(request,page=1){return pageResponse(await request(`${BASE}?page=${page}`));}
function requiredText(value,max){const s=String(value??'').trim();if(!s||s.length>max)throw new Error('Complete the required shipment references.');return s;}
export function shipmentPayload(target,form={}){
  if(!Number.isSafeInteger(target?.order_id)||target.order_id<=0||typeof target.expected_updated_at!=='string'||!Number.isFinite(Date.parse(target.expected_updated_at))||typeof target.fingerprint!=='string'||! /^[0-9a-f]{64}$/.test(target.fingerprint)||target.before!=='PROCESSING'||target.allocation_state!=='COMMITTED'||! [PACK,DISPATCH].includes(target.action))throw new Error('Choose a current eligible order.');
  const payload={order_id:target.order_id,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint};
  if(target.action===PACK){
    if(target.after!=='PROCESSING'||target.shipment_id!==null)throw new Error('Order already has a shipment.');
    const tracking=requiredText(form.tracking_number,120);if(!/^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$/.test(tracking))throw new Error('Invalid tracking number.');
    return {...payload,carrier:requiredText(form.carrier,100),tracking_number:tracking,packing_reference:requiredText(form.packing_reference,120)};
  }
  if(target.after!=='SHIPPED'||!Number.isSafeInteger(target.shipment_id)||target.shipment_id<=0||!Number.isSafeInteger(target.packing_approval_id)||target.packing_approval_id<=0)throw new Error('Approved packing evidence required.');
  return {...payload,handover_reference:requiredText(form.handover_reference,120)};
}
export function submitShipment(request,target,form,reason,otp,key){return request(BASE,{method:'POST',body:{action:target.action,payload:shipmentPayload(target,form),reason:reason.trim()},actionOtp:otp,idempotencyKey:key});}
export function shipmentDecisions(stage,status){return stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];}
export function decideShipment(request,row,stage,decision,note,otp,key){
  if(!Number.isSafeInteger(row?.id)||row.id<=0||!shipmentDecisions(stage,row.status).includes(decision))throw new Error('Decision not allowed for this stage.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
