const BASE='/api/crm/approvals/returns/';
export const REASONS=['DAMAGED','DEFECTIVE','WRONG_ITEM','NOT_AS_DESCRIBED','CHANGE_OF_MIND','OTHER'];
export const RECEIVE='CONFIRM_RETURN_RECEIPT',INSPECT='CONFIRM_RETURN_INSPECTION';
export const REPLACE='AUTHORIZE_REPLACEMENT',REFUND='AUTHORIZE_RETURN_REFUND';
export const ACTIONS=['AUTHORIZE_RETURN_PICKUP','DECLINE_RETURN_REQUEST',RECEIVE,INSPECT,REPLACE,REFUND];
const statusFor=action=>action===RECEIVE?'APPROVED':action===INSPECT?'ITEM_RECEIVED':[REPLACE,REFUND].includes(action)?'INSPECTED':'REQUESTED';
export const actionLabel=action=>action===ACTIONS[0]?'Authorize return pickup':action===ACTIONS[1]?'Decline return request':action===RECEIVE?'Confirm warehouse receipt':action===INSPECT?'Confirm warehouse inspection':action===REPLACE?'Authorize no-charge replacement':action===REFUND?'Authorize returned-product test refund':action;
const stages=['MAKER','REVIEWER','APPROVER'];
const positive=n=>Number.isSafeInteger(n)&&n>0;
function customerPath(order){if(typeof order!=='string'||!order||order.length>50)throw new Error('Invalid order.');return `/api/storefront/account/orders/${encodeURIComponent(order)}/returns/`;}
export async function customerReturns(request,order){const data=await request(customerPath(order));if(!Array.isArray(data?.items)||!Array.isArray(data?.requests)||typeof data.eligible!=='boolean')throw new Error('Return eligibility unavailable.');return data;}
export function customerReturnPayload(item,form){const quantity=Number(form.quantity),description=String(form.description||'').trim();if(!positive(item?.product_id)||!positive(quantity)||quantity>item.quantity||quantity>100||!REASONS.includes(form.reason)||!['REFUND','REPLACEMENT'].includes(form.preferred_resolution)||description.length<3||description.length>1000)throw new Error('Choose an eligible product, quantity, reason and preferred resolution.');return {product_id:item.product_id,quantity,reason:form.reason,description,preferred_resolution:form.preferred_resolution};}
export function createCustomerReturn(request,order,item,form){return request(customerPath(order),{method:'POST',body:customerReturnPayload(item,form)});}
export async function returnPolicy(request){const data=await request(`${BASE}capabilities/`);if(typeof data?.enabled!=='boolean'||!(data.stage===null||stages.includes(data.stage))||(!data.enabled&&data.stage!==null))throw new Error('Return policy unavailable.');return data;}
function page(data){if(!Array.isArray(data?.results)||!Number.isSafeInteger(data.count)||data.count<0)throw new Error('Invalid return response.');return data;}
export async function returnRecords(request,pageNumber=1,search='',targets=false,action=ACTIONS[0]){if(!ACTIONS.includes(action))throw new Error('Unknown return operation.');return page(await request(`${BASE}records/?${new URLSearchParams({page:String(pageNumber),search,...(targets?{targets:'1',action}:{})})}`));}
export async function returnQueue(request,pageNumber=1){return page(await request(`${BASE}?page=${pageNumber}`));}
const text=(value,min,max)=>{const v=typeof value==='string'?value.trim():'';if(v.length<min||v.length>max)throw new Error('Enter valid warehouse evidence.');return v;};
const count=value=>{if((typeof value!=='string'&&typeof value!=='number')||String(value).trim()===''||!Number.isSafeInteger(Number(value))||Number(value)<0||Number(value)>100)throw new Error('Enter whole quantities between 0 and 100.');return Number(value);};
export function returnPayload(target,action=ACTIONS[0],form={}){
  if(!ACTIONS.includes(action)||!positive(target?.return_id)||! /^[0-9a-f]{64}$/.test(target.fingerprint||'')||target.status!==statusFor(action))throw new Error('Select a current return request for this operation.');
  const payload={return_id:target.return_id,expected_fingerprint:target.fingerprint};
  if(action===RECEIVE){
    const reference=text(form.receipt_reference,3,120).toUpperCase(),quantity=count(form.received_quantity);
    const mode=form.serial_mode,serials=String(form.serial_numbers||'').split(/\r?\n/).map(v=>v.trim()).filter(Boolean);
    if(!/^[A-Z0-9][A-Z0-9._:/-]{2,119}$/.test(reference)||quantity!==target.quantity||form.physically_received!==true||!['SERIALIZED','NON_SERIALIZED'].includes(mode))throw new Error('Confirm exact physical receipt and segregation, reference and serial mode.');
    if(serials.some(v=>!/^[A-Za-z0-9][A-Za-z0-9._:/-]{0,119}$/.test(v))||new Set(serials.map(v=>v.toLowerCase())).size!==serials.length||(mode==='SERIALIZED'?serials.length!==quantity:serials.length!==0))throw new Error('Record one distinct serial per unit or select non-serialized.');
    Object.assign(payload,{receipt_reference:reference,received_quantity:quantity,serial_mode:mode,serial_numbers:serials,physically_received:true});
  }else if(action===INSPECT){
    const saleable=count(form.saleable_quantity),damaged=count(form.damaged_quantity),hold=count(form.hold_quantity);
    if(!positive(target.received_quantity)||saleable+damaged+hold!==target.received_quantity||form.identity_checked!==true)throw new Error('Confirm product identity; all condition counts must equal received quantity.');
    Object.assign(payload,{inspection_reference:text(form.inspection_reference,3,120),identity_reference:text(form.identity_reference,3,120),saleable_quantity:saleable,damaged_quantity:damaged,hold_quantity:hold,findings:text(form.findings,3,1000),identity_checked:true});
  }else if(action===REPLACE){
    if(target.preferred_resolution!=='REPLACEMENT'||!positive(target.disposition_id)||!positive(target.quantity)||!Number.isSafeInteger(target.stock_before)||target.stock_before<target.quantity||target.hold_quantity!==0||form.address_confirmed!==true)throw new Error('Replacement requires eligible disposition, stock and confirmed original address.');
    payload.address_confirmed=true;
  }else if(action===REFUND){
    if(target.preferred_resolution!=='REFUND'||!positive(target.disposition_id)||!positive(target.refund_amount_paise)||target.refund_amount_paise<100||target.refund_amount_paise>10000000||!positive(target.captured_amount_paise)||target.refund_amount_paise>target.captured_amount_paise||target.hold_quantity!==0)throw new Error('Invalid server refund evidence.');
  }
  return payload;
}
export function submitReturn(request,target,action,note,otp,key,warehouse){if(!ACTIONS.includes(action))throw new Error('Invalid return operation.');return request(BASE,{method:'POST',body:{action,payload:returnPayload(target,action,warehouse),reason:note.trim()},actionOtp:otp,idempotencyKey:key});}
export const returnDecisions=(stage,status)=>stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];
export function decideReturn(request,row,stage,decision,note,otp,key){if(!positive(row?.id)||!returnDecisions(stage,row.status).includes(decision))throw new Error('Decision not permitted.');return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});}
