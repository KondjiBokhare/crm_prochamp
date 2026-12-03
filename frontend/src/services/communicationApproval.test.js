import test from 'node:test';
import assert from 'node:assert/strict';
import {communicationPolicy, communicationProposal, submitCommunication, communicationDecisions, decideCommunication} from './communicationApproval.js';
const form={channel:'In-app',subject:'Update',body:'Your order is ready.',audience:'all',type:'general',link:'/orders',templateId:'',scheduledAt:''};
const row={id:12,status:'PENDING_REVIEW',expires_at:'2099-01-01T00:00:00Z'};
test('communication policy is server-owned and fails closed',async()=>{
 assert.deepEqual(await communicationPolicy(async()=>({enabled:true,stage:'MAKER'})),{enabled:true,stage:'MAKER'});
 await assert.rejects(()=>communicationPolicy(async()=>({enabled:false,stage:'MAKER'})));
 await assert.rejects(()=>communicationPolicy(async()=>({enabled:true,stage:'UNKNOWN'})));
});
test('compose sends an immutable proposal, not direct dispatch or actor fields',async()=>{
 const body=communicationProposal({...form,actor:'spoofed'},'Checked the message','123456');
 assert.equal(body.action,'PUBLISH_COMMUNICATION'); assert.equal(body.payload.actor,undefined);assert.equal(body.payload.otp,undefined);
 let called; await submitCommunication(async(...args)=>{called=args;},body,'123456','test-key');
 assert.equal(called[0],'/api/crm/approvals/communications/');assert.equal(called[1].actionOtp,'123456');assert.equal(called[1].idempotencyKey,'test-key');
 assert.throws(()=>communicationProposal(form,'short','123456'));
});
test('reviewer cannot approve, maker cannot decide, and expired proposal cannot publish',()=>{
 assert.deepEqual(communicationDecisions('MAKER',row.status),[]);
 assert.deepEqual(communicationDecisions('REVIEWER',row.status),['verify','reject']);
 assert.deepEqual(communicationDecisions('APPROVER','PENDING_APPROVAL'),['approve','reject']);
 for(const [r,stage,decision] of [[row,'REVIEWER','approve'],[row,'MAKER','verify'],[{...row,expires_at:'2000-01-01T00:00:00Z'},'REVIEWER','verify']])assert.throws(()=>decideCommunication(()=>{},r,stage,decision,'Checked the message','123456','key'));
});
test('decision uses scoped endpoint, fresh OTP and idempotency key',async()=>{
 let called;await decideCommunication(async(...args)=>{called=args;},row,'REVIEWER','verify','Checked the message','123456','key');
 assert.equal(called[0],'/api/crm/approvals/communications/12/decision/');assert.deepEqual(called[1].body,{decision:'verify',note:'Checked the message'});assert.equal(called[1].actionOtp,'123456');assert.equal(called[1].idempotencyKey,'key');
 assert.throws(()=>decideCommunication(()=>{},row,'REVIEWER','verify','Checked the message','','key'));
});
