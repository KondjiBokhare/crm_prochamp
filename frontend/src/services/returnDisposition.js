import {inventoryDecisions} from './inventoryApprovalService.js';
const BASE='/api/crm/approvals/inventory/disposition/';
export const ACTION='DISPOSE_INSPECTED_RETURN';
export async function readDispositionPolicy(request){const d=await request(`${BASE}capabilities/`);if(typeof d?.enabled!=='boolean'||![null,'MAKER','REVIEWER','APPROVER'].includes(d.stage)||(!d.enabled&&d.stage!==null))throw new Error('Invalid disposition policy.');return d;}
function checkedPage(data){if(!Array.isArray(data?.results)||!Number.isSafeInteger(data.count)||data.count<0)throw new Error('Invalid disposition records.');return data;}
export async function dispositionRecords(request,page=1,search='',targets=false){return checkedPage(await request(`${BASE}records/?${new URLSearchParams({page:String(page),search,...(targets?{targets:'1'}:{})})}`));}
export async function dispositionQueue(request,page=1){return checkedPage(await request(`${BASE}?page=${page}`));}
export function dispositionPayload(target,reference,confirmed){
  const ref=typeof reference==='string'?reference.trim().toUpperCase():'';
  const counts=[target?.saleable_quantity,target?.damaged_quantity,target?.hold_quantity];
  if(!Number.isSafeInteger(target?.return_id)||target.return_id<=0||target.status!=='INSPECTED'||!/^[0-9a-f]{64}$/.test(target.fingerprint||'')||!counts.every(n=>Number.isSafeInteger(n)&&n>=0&&n<=100)||!Number.isSafeInteger(target.received_quantity)||target.received_quantity<1||target.received_quantity>100||counts.reduce((a,b)=>a+b,0)!==target.received_quantity||!Number.isSafeInteger(target.stock_before)||target.stock_before<0||target.stock_before+counts[0]!==target.stock_after||target.stock_after>1000000||! /^[A-Z0-9][A-Z0-9._:/-]{2,119}$/.test(ref)||confirmed!==true)throw new Error('Select matching inspection, enter bin reference and confirm physical segregation.');
  return {return_id:target.return_id,expected_fingerprint:target.fingerprint,disposition_reference:ref,segregation_confirmed:true};
}
export function submitDisposition(request,target,reference,confirmed,note,otp,key){return request(BASE,{method:'POST',body:{action:ACTION,payload:dispositionPayload(target,reference,confirmed),reason:note.trim()},actionOtp:otp,idempotencyKey:key});}
export function decideDisposition(request,row,stage,decision,note,otp,key){if(row?.action!==ACTION||!Number.isSafeInteger(row.id)||row.id<=0||!inventoryDecisions(stage,row.status).includes(decision))throw new Error('Disposition decision not permitted.');return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});}
