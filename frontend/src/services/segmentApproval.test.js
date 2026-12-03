import test from 'node:test';
import assert from 'node:assert/strict';
import {segmentPolicy,segmentPayload,submitSegment,decideSegment} from './segmentApproval.js';
import {canAccessApprovalCenter} from './approvalCenter.js';
import {orderOutcomeInsights,customerMixInsights} from './analyticsInsights.js';
test('segment policy fails closed and accepts explicit stage',async()=>{
  assert.deepEqual(await segmentPolicy(async()=>({enabled:true,stage:'MAKER'})),{enabled:true,stage:'MAKER'});
  await assert.rejects(segmentPolicy(async()=>({enabled:false,stage:'MAKER'})),/Invalid/);
  await assert.rejects(segmentPolicy(async()=>({})),/Invalid/);
});
test('segment proposal allowlists rule and forwards OTP and identity',async()=>{
  const payload=segmentPayload({name:' Buyers ',description:'',rule:'repeat',status:'Active',customers:[42]});
  assert.deepEqual(payload,{name:'Buyers',description:'',rule:'repeat',is_active:true});
  assert.throws(()=>segmentPayload({name:'Bad',rule:'arbitrary',status:'Active'}),/valid/);
  await submitSegment(async(path,options)=>{assert.equal(path,'/api/crm/approvals/segments/');assert.equal(options.actionOtp,'123456');assert.equal(options.idempotencyKey,'key');assert.equal(options.body.action,'CREATE_SEGMENT');},payload,'reason long enough','123456','key');
});
test('segment decisions require matching stage and approval center respects explicit grants',()=>{
  assert.throws(()=>decideSegment(()=>{}, {id:1,status:'PENDING_REVIEW'},'APPROVER','approve','note','123456','key'),/not permitted/);
  const user={role:'SALES',isAuthenticated:true,active:true,organizationId:1,permissions:['segments'],approvalAuthorities:{segments:'MAKER'}};
  assert.equal(canAccessApprovalCenter(user),true);assert.equal(canAccessApprovalCenter({...user,role:'OPERATIONS'}),true);assert.equal(canAccessApprovalCenter({...user,permissions:[]}),false);
});
test('analytics uses only known consistent aggregates and handles zero denominators',()=>{
  assert.deepEqual(orderOutcomeInsights({totalOrders:10,deliveredOrders:6,cancelledOrders:2}).map(x=>x.percent),[60,20,20]);
  assert.equal(orderOutcomeInsights({totalOrders:1,deliveredOrders:2,cancelledOrders:0}),null);
  assert.equal(orderOutcomeInsights({totalOrders:0,deliveredOrders:0,cancelledOrders:0})[0].percent,null);
  assert.equal(customerMixInsights({totalCustomers:10,activeCustomers:8})[1].value,2);
  assert.equal(customerMixInsights({totalCustomers:10}),null);
});
