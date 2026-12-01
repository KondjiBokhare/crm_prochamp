import test from 'node:test';
import assert from 'node:assert/strict';
import {readFulfillmentPolicy,listFulfillmentTargets,fulfillmentPayload,submitFulfillment,fulfillmentDecisions,decideFulfillment} from './orderFulfillmentApproval.js';
const target={order_id:42,expected_updated_at:'2026-12-02T00:00:00.123456Z',before:'CONFIRMED',after:'PROCESSING',allocation_state:'COMMITTED',fingerprint:'a'.repeat(64),amount:'5000.00',payment:'COD'};
test('server capability must be explicit and valid',async()=>{assert.deepEqual(await readFulfillmentPolicy(async()=>({enabled:true,stage:'MAKER'})),{enabled:true,stage:'MAKER'});for(const v of [null,{enabled:'true',stage:'MAKER'},{enabled:false,stage:'MAKER'}])await assert.rejects(readFulfillmentPolicy(async()=>v));});
test('target list stays within local tenant-scoped endpoint',async()=>{await listFulfillmentTargets(async path=>{assert.equal(path,'/api/crm/approvals/orders/targets/?search=TG-1&page=2');return {results:[target],count:1};},'TG-1',2);});
test('proposal includes only ID, exact version and fingerprint; invalid targets rejected',()=>{assert.deepEqual(fulfillmentPayload(target),{order_id:42,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint});for(const v of [{...target,before:'PENDING'},{...target,allocation_state:'HELD'},{...target,order_id:0}])assert.throws(()=>fulfillmentPayload(v));});
test('submission uses dedicated approval route, MFA and identity',async()=>{await submitFulfillment(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/orders/');assert.equal(opts.actionOtp,'123456');assert.equal(opts.idempotencyKey,'identity');assert.deepEqual(opts.body,{action:'AUTHORIZE_FULFILLMENT',payload:fulfillmentPayload(target),reason:'Check'});},target,' Check ','123456','identity');});
test('decision stages and local route restrict approval',async()=>{assert.deepEqual(fulfillmentDecisions('APPROVER','PENDING_REVIEW'),[]);assert.throws(()=>decideFulfillment(()=>{}, {id:1,status:'PENDING_REVIEW'},'APPROVER','approve','note','123456','key'));await decideFulfillment(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/orders/1/decision/');assert.deepEqual(opts.body,{decision:'approve',note:'note'});assert.equal(opts.actionOtp,'123456');assert.equal(opts.idempotencyKey,'key');},{id:1,status:'PENDING_APPROVAL'},'APPROVER','approve','note','123456','key');});

test('cancellation searches only explicit supported action and submits exact snapshot identity',async()=>{
  const cancelled={...target,action:'CANCEL_UNPACKED_COD',before:'PROCESSING',after:'CANCELLED',restore_units:2};
  await listFulfillmentTargets(async path=>{assert.equal(path,'/api/crm/approvals/orders/targets/?search=TG-1&page=1&action=CANCEL_UNPACKED_COD');return {results:[cancelled],count:1};},'TG-1',1,'CANCEL_UNPACKED_COD');
  await submitFulfillment(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/orders/');assert.deepEqual(opts.body,{action:'CANCEL_UNPACKED_COD',payload:fulfillmentPayload(cancelled),reason:'Customer requested'});assert.equal(opts.actionOtp,'123456');assert.equal(opts.idempotencyKey,'key');},cancelled,'Customer requested','123456','key');
});
test('rejects unsupported operation, shipped cancellation, missing restoration and wrong transition',()=>{
  const cancel={...target,action:'CANCEL_UNPACKED_COD',after:'CANCELLED',restore_units:2};
  for(const v of [{...cancel,before:'SHIPPED'},{...cancel,restore_units:0},{...cancel,after:'PROCESSING'},{...target,action:'REFUND'}])assert.throws(()=>fulfillmentPayload(v));
});
