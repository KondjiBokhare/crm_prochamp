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

test('paid refund uses server snapshot only, never a client amount',async()=>{
  const refund={...target,action:'CANCEL_UNPACKED_PAID',after:'CANCELLED',restore_units:2,refund_amount_paise:500000};
  await listFulfillmentTargets(async path=>{assert.ok(path.endsWith('action=CANCEL_UNPACKED_PAID'));return {results:[refund],count:1};},'',1,refund.action);
  await submitFulfillment(async(path,opts)=>{assert.equal(opts.body.action,refund.action);assert.deepEqual(opts.body.payload,fulfillmentPayload(refund));assert.equal(opts.body.payload.refund_amount_paise,undefined);},refund,'Cancel','123456','key');
  for(const v of [{...refund,refund_amount_paise:0},{...refund,refund_amount_paise:10000001},{...refund,before:'SHIPPED'}])assert.throws(()=>fulfillmentPayload(v));
});

test('packed cancellation requires explicit physical attestation and exact snapshot',async()=>{
  const packed={...target,action:'CANCEL_PACKED_COD',before:'PROCESSING',after:'CANCELLED',restore_units:2,shipment_id:7};
  for(const evidence of [{},{reference:'UNPACK-1',saleable:false},{reference:' ',saleable:true}])assert.throws(()=>fulfillmentPayload(packed,evidence));
  const warehouse={reference:' UNPACK-1 ',saleable:true};
  await submitFulfillment(async(path,opts)=>{assert.equal(opts.body.action,packed.action);assert.deepEqual(opts.body.payload,{order_id:42,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint,warehouse_reference:'UNPACK-1',all_items_saleable:true});},packed,'Cancel','123456','key',warehouse);
  assert.throws(()=>fulfillmentPayload({...packed,before:'SHIPPED'},warehouse));
});
test('packed paid refund never sends a client amount',async()=>{
  const packed={...target,action:'CANCEL_PACKED_PAID',before:'PROCESSING',after:'CANCELLED',restore_units:2,shipment_id:7,refund_amount_paise:500000};
  await listFulfillmentTargets(async path=>{assert.ok(path.endsWith('action=CANCEL_PACKED_PAID'));return {results:[packed],count:1};},'',1,packed.action);
  const payload=fulfillmentPayload(packed,{reference:'UNPACK-1',saleable:true});assert.equal(payload.refund_amount_paise,undefined);
  assert.throws(()=>fulfillmentPayload({...packed,refund_amount_paise:0},{reference:'UNPACK-1',saleable:true}));
});
