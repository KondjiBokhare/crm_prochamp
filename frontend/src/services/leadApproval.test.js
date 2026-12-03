import test from 'node:test';
import assert from 'node:assert/strict';
import { LEAD_EMPTY, leadPolicy, leadPayload, leadTargets, leadStaff, submitLead, decideLead } from './leadApproval.js';
import { approvalCoverage } from '../auth/permissionRecommendations.js';
import { eligibleApprovalModule } from '../auth/approvalAuthorities.js';
const target={lead_id:1,fingerprint:'a'.repeat(64),details:{status:'Qualified'}};
const form={...LEAD_EMPTY,name:' Prospect ',email:' TEST@example.com ',assigned_to:'spoof',status:'Proposal'};
test('lead policy fails closed and coverage supports cross-department assignment',async()=>{
  assert.deepEqual(await leadPolicy(async()=>({enabled:true,stage:'MAKER'})),{enabled:true,stage:'MAKER'});
  await assert.rejects(leadPolicy(async()=>({enabled:false,stage:'MAKER'})),/Invalid/);
  assert.ok(approvalCoverage('leads'));assert.equal(eligibleApprovalModule('MARKETING','leads'),true);
});
test('new lead starts New and editable payload never includes owner or history',()=>{
  const p=leadPayload('CREATE_LEAD',form);assert.equal(p.status,'New');assert.equal(p.email,'test@example.com');assert.equal(p.name,'Prospect');assert.equal('assigned_to' in p,false);
  const edit=leadPayload('UPDATE_LEAD',form,target);assert.equal(edit.details.status,'Proposal');assert.equal(edit.fingerprint,target.fingerprint);
});
test('assignment requires explicit owner and follow-up only sends intended fields',()=>{
  assert.throws(()=>leadPayload('ASSIGN_LEAD',{staff_id:''},target));
  assert.equal(leadPayload('ASSIGN_LEAD',{staff_id:'unassigned'},target).staff_id,null);
  assert.equal(leadPayload('ASSIGN_LEAD',{staff_id:'12'},target).staff_id,12);
  assert.deepEqual(leadPayload('LOG_FOLLOWUP',{type:'Call',summary:' Quote ',next_follow_up_at:''},target),{lead_id:1,fingerprint:target.fingerprint,type:'Call',summary:'Quote',next_follow_up_at:null});
});
test('conversion binds exact target and rejects unqualified lead',()=>{
  assert.deepEqual(leadPayload('CONVERT_LEAD',{},target),{lead_id:1,fingerprint:target.fingerprint});
  assert.throws(()=>leadPayload('CONVERT_LEAD',{}, {...target,details:{status:'New'}}));
  assert.throws(()=>leadPayload('CONVERT_LEAD',{}, {...target,fingerprint:'invalid'}));
});
test('lead APIs use scoped paths, OTP, retry identity and correct decision stage',async()=>{
  const request=async(path,opts)=>({path,opts,results:[]});
  assert.equal((await leadTargets(request,2,'x & y')).path,'/api/crm/approvals/leads/targets/?page=2&search=x+%26+y');
  assert.equal((await leadStaff(request,1)).path,'/api/crm/approvals/leads/staff/?page=1');
  const submitted=await submitLead(request,'CREATE_LEAD',leadPayload('CREATE_LEAD',form),' reason text ','123456','key');
  assert.equal(submitted.opts.actionOtp,'123456');assert.equal(submitted.opts.idempotencyKey,'key');
  assert.throws(()=>decideLead(request,{id:1,status:'PENDING_REVIEW'},'APPROVER','approve','note','123456','key'));
  const decided=await decideLead(request,{id:1,status:'PENDING_APPROVAL'},'APPROVER','reject','note','123456','key');assert.equal(decided.path,'/api/crm/approvals/leads/1/decision/');
});
