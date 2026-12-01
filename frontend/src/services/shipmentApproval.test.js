import test from 'node:test';
import assert from 'node:assert/strict';
import {PACK,DISPATCH,readShipmentPolicy,listShipmentTargets,shipmentPayload,submitShipment,shipmentDecisions,decideShipment} from './shipmentApproval.js';
const target={order_id:7,expected_updated_at:'2026-12-01T20:00:00Z',fingerprint:'a'.repeat(64),allocation_state:'COMMITTED',action:PACK,before:'PROCESSING',after:'PROCESSING',shipment_id:null};
const form={carrier:' Courier ',tracking_number:'AWB-12',packing_reference:'PK-1',status:'SHIPPED'};
test('packing submission strictly allowlists fields and validates tracking reference',()=>{
 assert.deepEqual(shipmentPayload(target,form),{order_id:7,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint,carrier:'Courier',tracking_number:'AWB-12',packing_reference:'PK-1'});
 for(const tracking_number of ['','<script>','javascript:foo','x'.repeat(121)])assert.throws(()=>shipmentPayload(target,{...form,tracking_number}));
 assert.throws(()=>shipmentPayload({...target,shipment_id:3},form));
});
test('dispatch requires an approved packing reference and accepts only handover reference',()=>{
 const dispatch={...target,action:DISPATCH,after:'SHIPPED',shipment_id:9,packing_approval_id:11};
 assert.throws(()=>shipmentPayload({...dispatch,packing_approval_id:null},{handover_reference:'D1'}));
 assert.deepEqual(shipmentPayload(dispatch,{...form,handover_reference:' D1 '}),{order_id:7,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint,handover_reference:'D1'});
});
test('server policy must be valid and targets use a fixed path',async()=>{
 await assert.rejects(readShipmentPolicy(async()=>({enabled:false,stage:'MAKER'})));
 assert.deepEqual(await readShipmentPolicy(async()=>({enabled:true,stage:'MAKER'})),{enabled:true,stage:'MAKER'});
 await listShipmentTargets(async path=>{assert.match(path,/^\/api\/crm\/approvals\/shipments\/targets\/\?/);return {results:[],count:0}},'TG-7',2);
});
test('shipment requests use proposal endpoint, fresh OTP and retry identity',async()=>{
 await submitShipment(async(path,options)=>{assert.equal(path,'/api/crm/approvals/shipments/');assert.equal(options.body.action,PACK);assert.equal(options.actionOtp,'123456');assert.equal(options.idempotencyKey,'uuid');assert.equal(options.body.payload.status,undefined);},target,form,' reason ','123456','uuid');
});
test('only eligible reviewer or approver decisions use the decision endpoint',async()=>{
 assert.deepEqual(shipmentDecisions('MAKER','PENDING_APPROVAL'),[]);
 assert.deepEqual(shipmentDecisions('REVIEWER','PENDING_REVIEW'),['verify','reject']);
 assert.throws(()=>decideShipment(()=>{}, {id:1,status:'PENDING_REVIEW'},'APPROVER','approve','note','123456','uuid'));
 await decideShipment(async(path,options)=>{assert.equal(path,'/api/crm/approvals/shipments/1/decision/');assert.deepEqual(options.body,{decision:'approve',note:'note'});}, {id:1,status:'PENDING_APPROVAL'},'APPROVER','approve','note','123456','uuid');
});
