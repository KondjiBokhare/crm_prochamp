const BASE='/api/crm/approvals/returns/';
export const REASONS=['DAMAGED','DEFECTIVE','WRONG_ITEM','NOT_AS_DESCRIBED','CHANGE_OF_MIND','OTHER'];
export const ACTIONS=['AUTHORIZE_RETURN_PICKUP','DECLINE_RETURN_REQUEST'];
export const actionLabel=action=>action===ACTIONS[0]?'Authorize return pickup':action===ACTIONS[1]?'Decline return request':action;
const stages=['MAKER','REVIEWER','APPROVER'];
const positive=n=>Number.isSafeInteger(n)&&n>0;
function customerPath(order){if(typeof order!=='string'||!order||order.length>50)throw new Error('Invalid order.');return `/api/storefront/account/orders/${encodeURIComponent(order)}/returns/`;}
export async function customerReturns(request,order){const data=await request(customerPath(order));if(!Array.isArray(data?.items)||!Array.isArray(data?.requests)||typeof data.eligible!=='boolean')throw new Error('Return eligibility unavailable.');return data;}
export function customerReturnPayload(item,form){const quantity=Number(form.quantity),description=String(form.description||'').trim();if(!positive(item?.product_id)||!positive(quantity)||quantity>item.quantity||quantity>100||!REASONS.includes(form.reason)||!['REFUND','REPLACEMENT'].includes(form.preferred_resolution)||description.length<3||description.length>1000)throw new Error('Choose an eligible product, quantity, reason and preferred resolution.');return {product_id:item.product_id,quantity,reason:form.reason,description,preferred_resolution:form.preferred_resolution};}
export function createCustomerReturn(request,order,item,form){return request(customerPath(order),{method:'POST',body:customerReturnPayload(item,form)});}
export async function returnPolicy(request){const data=await request(`${BASE}capabilities/`);if(typeof data?.enabled!=='boolean'||!(data.stage===null||stages.includes(data.stage))||(!data.enabled&&data.stage!==null))throw new Error('Return policy unavailable.');return data;}
function page(data){if(!Array.isArray(data?.results)||!Number.isSafeInteger(data.count)||data.count<0)throw new Error('Invalid return response.');return data;}
export async function returnRecords(request,pageNumber=1,search='',targets=false){return page(await request(`${BASE}records/?${new URLSearchParams({page:String(pageNumber),search,...(targets?{targets:'1'}:{})})}`));}
export async function returnQueue(request,pageNumber=1){return page(await request(`${BASE}?page=${pageNumber}`));}
export function returnPayload(target){if(!positive(target?.return_id)||! /^[0-9a-f]{64}$/.test(target.fingerprint||'')||target.status!=='REQUESTED')throw new Error('Select a current return request.');return {return_id:target.return_id,expected_fingerprint:target.fingerprint};}
export function submitReturn(request,target,action,note,otp,key){if(!ACTIONS.includes(action))throw new Error('Invalid return operation.');return request(BASE,{method:'POST',body:{action,payload:returnPayload(target),reason:note.trim()},actionOtp:otp,idempotencyKey:key});}
export const returnDecisions=(stage,status)=>stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];
export function decideReturn(request,row,stage,decision,note,otp,key){if(!positive(row?.id)||!returnDecisions(stage,row.status).includes(decision))throw new Error('Decision not permitted.');return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});}
