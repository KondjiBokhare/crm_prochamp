import test from 'node:test';
import assert from 'node:assert/strict';
import {PACK,DISPATCH,OUT_FOR_DELIVERY,DELIVER,EXCEPTION,selectShipmentOperation,readShipmentPolicy,listShipmentTargets,shipmentPayload,submitShipment,shipmentDecisions,decideShipment} from './shipmentApproval.js';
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

const moving={...target,before:'SHIPPED',after:'SHIPPED',action:OUT_FOR_DELIVERY,shipment_before:'IN_TRANSIT',shipment_after:'OUT_FOR_DELIVERY',allowed_actions:[OUT_FOR_DELIVERY,EXCEPTION],shipment_id:9,packing_approval_id:11,dispatch_approval_id:12,cod_collection_required:true,amount:'2000.00'};
test('delivery exception operation can be selected without changing snapshot fingerprint',()=>{
 const t=selectShipmentOperation(moving,EXCEPTION);assert.equal(t.fingerprint,moving.fingerprint);assert.equal(t.shipment_after,'EXCEPTION');assert.throws(()=>selectShipmentOperation(moving,DELIVER));
 assert.deepEqual(shipmentPayload(t,{delivery_reference:'EX-1',cod_collected_amount:'2000.00'}),{order_id:7,expected_updated_at:target.expected_updated_at,expected_fingerprint:target.fingerprint,delivery_reference:'EX-1'});
});
test('COD delivery requires exact amount and order-specific collection receipt',()=>{
 const t=selectShipmentOperation({...moving,shipment_before:'OUT_FOR_DELIVERY',allowed_actions:[DELIVER,EXCEPTION]},DELIVER);
 assert.throws(()=>shipmentPayload(t,{delivery_reference:'POD',cod_collected_amount:'1999.99',cod_collection_reference:'COD-1'}));assert.throws(()=>shipmentPayload(t,{delivery_reference:'POD',cod_collected_amount:'2000'}));
 const p=shipmentPayload(t,{delivery_reference:'POD',cod_collected_amount:'2000',cod_collection_reference:'COD-1',status:'PAID'});assert.equal(p.cod_collected_amount,'2000.00');assert.equal(p.status,undefined);
});
test('prepaid delivery does not forward COD fields and requires dispatch evidence',()=>{
 const t=selectShipmentOperation({...moving,shipment_before:'OUT_FOR_DELIVERY',allowed_actions:[DELIVER,EXCEPTION],cod_collection_required:false},DELIVER);
 assert.throws(()=>shipmentPayload({...t,dispatch_approval_id:null},{delivery_reference:'POD'}));assert.equal(shipmentPayload(t,{delivery_reference:'POD',cod_collected_amount:'2000'}).cod_collected_amount,undefined);
});
