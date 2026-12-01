const BASE='/api/crm/approvals/shipments/';
const STAGES=['MAKER','REVIEWER','APPROVER'];
export const PACK='CONFIRM_PACKING', DISPATCH='CONFIRM_DISPATCH', OUT_FOR_DELIVERY='CONFIRM_OUT_FOR_DELIVERY', DELIVER='CONFIRM_DELIVERY', EXCEPTION='REPORT_DELIVERY_EXCEPTION';
export const shipmentActionLabels={ [PACK]:'Packing', [DISPATCH]:'Dispatch', [OUT_FOR_DELIVERY]:'Out for delivery', [DELIVER]:'Confirm delivery', [EXCEPTION]:'Delivery exception' };
const transitions={IN_TRANSIT:[OUT_FOR_DELIVERY,EXCEPTION],OUT_FOR_DELIVERY:[DELIVER,EXCEPTION],EXCEPTION:[OUT_FOR_DELIVERY]};
const destination={ [OUT_FOR_DELIVERY]:'OUT_FOR_DELIVERY', [DELIVER]:'DELIVERED', [EXCEPTION]:'EXCEPTION' };
export function selectShipmentOperation(target,action){
  if(!target||target.before!=='SHIPPED'||!Array.isArray(target.allowed_actions)||!target.allowed_actions.includes(action)||!transitions[target.shipment_before]?.includes(action))throw new Error('Choose an allowed delivery operation.');
  return {...target,action,shipment_after:destination[action],after:action===DELIVER?'DELIVERED':'SHIPPED'};
}
function money(value){const s=String(value??'').trim();if(!/^\d{1,10}(?:\.\d{1,2})?$/.test(s))throw new Error('Enter a valid COD collection amount.');const [whole,fraction='']=s.split('.');return `${BigInt(whole)}.${fraction.padEnd(2,'0')}`;}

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
  if(!Number.isSafeInteger(target?.order_id)||target.order_id<=0||typeof target.expected_updated_at!=='string'||!Number.isFinite(Date.parse(target.expected_updated_at))||typeof target.fingerprint!=='string'||! /^[0-9a-f]{64}$/.test(target.fingerprint)||target.allocation_state!=='COMMITTED'||!Object.hasOwn(shipmentActionLabels,target.action))throw new Error('Choose a current eligible order.');
  const payload={order_id:target.order_id,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint};
  if(target.action===PACK){
    if(target.before!=='PROCESSING')throw new Error('Order is not processing.');
    if(target.after!=='PROCESSING'||target.shipment_id!==null)throw new Error('Order already has a shipment.');
    const tracking=requiredText(form.tracking_number,120);if(!/^[A-Za-z0-9][A-Za-z0-9._/-]{0,119}$/.test(tracking))throw new Error('Invalid tracking number.');
    return {...payload,carrier:requiredText(form.carrier,100),tracking_number:tracking,packing_reference:requiredText(form.packing_reference,120)};
  }
  if(!Number.isSafeInteger(target.shipment_id)||target.shipment_id<=0||!Number.isSafeInteger(target.packing_approval_id)||target.packing_approval_id<=0)throw new Error('Approved packing evidence required.');
  if(target.action===DISPATCH){
    if(target.before!=='PROCESSING'||target.after!=='SHIPPED')throw new Error('Invalid dispatch transition.');
    return {...payload,handover_reference:requiredText(form.handover_reference,120)};
  }
  const expected=selectShipmentOperation(target,target.action);
  if(expected.shipment_after!==target.shipment_after||expected.after!==target.after||!Number.isSafeInteger(target.dispatch_approval_id)||target.dispatch_approval_id<=0||typeof target.cod_collection_required!=='boolean')throw new Error('Approved dispatch evidence required.');
  const result={...payload,delivery_reference:requiredText(form.delivery_reference,120)};
  if(target.action===DELIVER&&target.cod_collection_required){
    const amount=money(form.cod_collected_amount);if(amount!==money(target.amount))throw new Error('COD amount must match the order total.');
    return {...result,cod_collection_reference:requiredText(form.cod_collection_reference,120),cod_collected_amount:amount};
  }
  return result;
}
export function submitShipment(request,target,form,reason,otp,key){return request(BASE,{method:'POST',body:{action:target.action,payload:shipmentPayload(target,form),reason:reason.trim()},actionOtp:otp,idempotencyKey:key});}
export function shipmentDecisions(stage,status){return stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];}
export function decideShipment(request,row,stage,decision,note,otp,key){
  if(!Number.isSafeInteger(row?.id)||row.id<=0||!shipmentDecisions(stage,row.status).includes(decision))throw new Error('Decision not allowed for this stage.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
