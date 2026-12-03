const BASE = '/api/crm/approvals/leads/';
export const LEAD_ACTIONS = Object.freeze({CREATE_LEAD:'Create lead',UPDATE_LEAD:'Update details / status',ASSIGN_LEAD:'Assign owner',LOG_FOLLOWUP:'Log follow-up',CONVERT_LEAD:'Convert to customer'});
export const LEAD_SOURCES = ['Website','Product Enquiry','Campaign','Referral','Social Media','Phone','Email','Event','Other'];
export const LEAD_STATUSES = ['New','Contacted','Qualified','Proposal','Lost'];
export const LEAD_EMPTY = {name:'',email:'',phone:'',company:'Independent',city:'',source:'Website',status:'New',score:50,estimated_value:'0.00',next_follow_up_at:'',notes:''};
export async function leadPolicy(request) {
  const value = await request(`${BASE}capabilities/`);
  if (typeof value?.enabled !== 'boolean' || ![null,'MAKER','REVIEWER','APPROVER'].includes(value.stage) || (!value.enabled && value.stage !== null)) throw new Error('Invalid lead approval policy.');
  return value;
}
async function readPage(request,path,page,search='') {
  const query = new URLSearchParams({page:String(page)});
  if(search) query.set('search',search);
  const value = await request(`${BASE}${path}?${query}`);
  if(!Array.isArray(value?.results)) throw new Error('Invalid lead approval records.');
  return value;
}
export const leadQueue = (request,page) => readPage(request,'',page);
export const leadTargets = (request,page,search) => readPage(request,'targets/',page,search);
export const leadStaff = (request,page) => readPage(request,'staff/',page);
export const leadDecisions = (stage,status) => stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];
const date = value => value || null;
function details(form,create) {
  const name=String(form.name||'').trim(),email=String(form.email||'').trim().toLowerCase(),score=Number(form.score),amount=String(form.estimated_value).trim();
  if(!name||name.length>120||!email||!Number.isInteger(score)||score<0||score>100||!/^\d{1,10}(\.\d{1,2})?$/.test(amount)||!LEAD_SOURCES.includes(form.source)||!LEAD_STATUSES.includes(form.status)) throw new Error('Enter valid lead details.');
  return {name,email,phone:String(form.phone||'').trim(),company:String(form.company||'').trim(),city:String(form.city||'').trim(),source:form.source,status:create?'New':form.status,score,estimated_value:amount,next_follow_up_at:date(form.next_follow_up_at),notes:String(form.notes||'').trim()};
}
export function leadPayload(action,form,target) {
  if(!Object.hasOwn(LEAD_ACTIONS,action)) throw new Error('Invalid lead action.');
  if(action==='CREATE_LEAD') return details(form,true);
  if(!Number.isSafeInteger(target?.lead_id)||target.lead_id<1||!(/^[a-f0-9]{64}$/).test(target.fingerprint)) throw new Error('Select a current lead record.');
  const result={lead_id:target.lead_id,fingerprint:target.fingerprint};
  if(action==='UPDATE_LEAD') return {...result,details:details(form,false)};
  if(action==='ASSIGN_LEAD') {
    if(form.staff_id==='') throw new Error('Choose an owner or explicitly select Unassigned.');
    const id=form.staff_id==='unassigned'?null:Number(form.staff_id);
    if(id!==null&&(!Number.isSafeInteger(id)||id<1)) throw new Error('Choose a valid owner.');
    return {...result,staff_id:id};
  }
  if(action==='LOG_FOLLOWUP') {
    const summary=String(form.summary||'').trim();
    if(!summary||summary.length>1000||!['Call','Email','Meeting','Note'].includes(form.type)) throw new Error('Enter valid follow-up details.');
    return {...result,type:form.type,summary,next_follow_up_at:date(form.next_follow_up_at)};
  }
  if(!['Qualified','Proposal'].includes(target.details?.status)) throw new Error('Only qualified or proposal-stage leads may be converted.');
  return result;
}
export const submitLead = (request,action,payload,reason,otp,key) => request(BASE,{method:'POST',body:{action,payload,reason:reason.trim()},actionOtp:otp,idempotencyKey:key});
export function decideLead(request,row,stage,decision,note,otp,key) {
  if(!Number.isSafeInteger(row?.id)||row.id<1||!leadDecisions(stage,row.status).includes(decision)) throw new Error('Decision not permitted.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
