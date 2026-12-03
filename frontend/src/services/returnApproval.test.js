import test from 'node:test';
import assert from 'node:assert/strict';
import {customerReturnPayload,createCustomerReturn,returnPolicy,returnRecords,returnPayload,submitReturn,returnDecisions,decideReturn,ACTIONS} from './returnApproval.js';
const item={product_id:1,quantity:2};const form={quantity:'1',reason:'DEFECTIVE',description:' Broken ',preferred_resolution:'REPLACEMENT',status:'APPROVED',amount:500};
const target={return_id:4,status:'REQUESTED',fingerprint:'a'.repeat(64),amount:500};
test('customer payload is allowlisted and validates purchased quantity',()=>{assert.deepEqual(customerReturnPayload(item,form),{product_id:1,quantity:1,reason:'DEFECTIVE',description:'Broken',preferred_resolution:'REPLACEMENT'});for(const quantity of [0,3,1.5,'abc'])assert.throws(()=>customerReturnPayload(item,{...form,quantity}));});
test('return submission uses customer-scoped endpoint and no payment mutation',async()=>{await createCustomerReturn((path,opts)=>{assert.equal(path,'/api/storefront/account/orders/TG-1/returns/');assert.equal(opts.method,'POST');assert.ok(!('amount'in opts.body));},'TG-1',item,form);});
test('policy fails closed and maker target search stays local',async()=>{await assert.rejects(returnPolicy(async()=>({enabled:false,stage:'MAKER'})));assert.deepEqual(await returnPolicy(async()=>({enabled:true,stage:null})),{enabled:true,stage:null});await returnRecords(async path=>{assert.ok(path.startsWith('/api/crm/approvals/returns/records/?'));assert.ok(path.includes('targets=1'));return {results:[],count:0};},1,'TG-1',true);});
test('staff proposal includes exact fingerprint, explicit action, MFA and idempotency',()=>{assert.deepEqual(returnPayload(target),{return_id:4,expected_fingerprint:'a'.repeat(64)});assert.throws(()=>returnPayload({...target,status:'APPROVED'}));submitReturn((path,opts)=>{assert.equal(path,'/api/crm/approvals/returns/');assert.equal(opts.body.action,ACTIONS[1]);assert.equal(opts.actionOtp,'123456');assert.equal(opts.idempotencyKey,'key');},target,ACTIONS[1],'Reason','123456','key');});
test('final decision available only at correct stage',()=>{assert.deepEqual(returnDecisions('REVIEWER','PENDING_REVIEW'),['verify','reject']);assert.deepEqual(returnDecisions('MAKER','PENDING_APPROVAL'),[]);assert.throws(()=>decideReturn(()=>{}, {id:4,status:'PENDING_REVIEW'},'APPROVER','approve','Reason','123456','key'));decideReturn((path,opts)=>{assert.equal(path,'/api/crm/approvals/returns/4/decision/');assert.equal(opts.body.decision,'approve');},{id:4,status:'PENDING_APPROVAL'},'APPROVER','approve','Reason','123456','key');});

test('warehouse receipt requires exact quantity, serial mode and physical attestation',()=>{
 const t={...target,status:'APPROVED',quantity:2},f={receipt_reference:'wh-123',received_quantity:'2',serial_mode:'SERIALIZED',serial_numbers:'sn-a\nsn-b',physically_received:true};
 const p=returnPayload(t,ACTIONS[2],f);assert.deepEqual(p.serial_numbers,['sn-a','sn-b']);assert.equal(p.receipt_reference,'WH-123');assert.equal(p.received_quantity,2);
 for(const changes of [{received_quantity:1},{serial_numbers:'a\nA'},{serial_mode:'NON_SERIALIZED'},{physically_received:false}])assert.throws(()=>returnPayload(t,ACTIONS[2],{...f,...changes}));
 assert.deepEqual(returnPayload(t,ACTIONS[2],{...f,serial_mode:'NON_SERIALIZED',serial_numbers:''}).serial_numbers,[]);
});
test('inspection enforces condition totals and sends only warehouse evidence',()=>{
 const t={...target,status:'ITEM_RECEIVED',received_quantity:2};const f={inspection_reference:'QC-1',identity_reference:'ID-1',saleable_quantity:'1',damaged_quantity:'0',hold_quantity:'1',findings:'Inspected',identity_checked:true,amount:1000};
 const p=returnPayload(t,ACTIONS[3],f);assert.equal(p.saleable_quantity,1);assert.equal(p.hold_quantity,1);assert.ok(!('amount' in p));
 for(const changes of [{saleable_quantity:0},{damaged_quantity:-1},{hold_quantity:''},{identity_checked:false}])assert.throws(()=>returnPayload(t,ACTIONS[3],{...f,...changes}));
 assert.throws(()=>returnPayload({...t,status:'APPROVED'},ACTIONS[3],f));
});
test('warehouse operation routes target query and submission through shared approval endpoints',async()=>{
 await returnRecords(async path=>{assert.ok(path.includes('targets=1'));assert.ok(path.includes('action=CONFIRM_RETURN_RECEIPT'));return {results:[],count:0};},1,'',true,ACTIONS[2]);
 const t={...target,status:'APPROVED',quantity:1},f={receipt_reference:'WH-1',received_quantity:'1',serial_mode:'NON_SERIALIZED',serial_numbers:'',physically_received:true};
 await submitReturn(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/returns/');assert.equal(opts.body.action,ACTIONS[2]);assert.deepEqual(opts.body.payload,returnPayload(t,ACTIONS[2],f));assert.equal(opts.actionOtp,'123456');assert.equal(opts.idempotencyKey,'same-key');},t,ACTIONS[2],'Receive','123456','same-key',f);
});

test('replacement requires disposed same-SKU stock and original address attestation',async()=>{
 const t={...target,status:'INSPECTED',preferred_resolution:'REPLACEMENT',disposition_id:8,quantity:2,stock_before:4,hold_quantity:0};const f={address_confirmed:true,quantity:100,amount:1000};
 const action=ACTIONS[4];assert.equal(action,'AUTHORIZE_REPLACEMENT');assert.deepEqual(returnPayload(t,action,f),{return_id:4,expected_fingerprint:'a'.repeat(64),address_confirmed:true});
 for(const changes of [{hold_quantity:1},{preferred_resolution:'REFUND'},{stock_before:1},{disposition_id:null}])assert.throws(()=>returnPayload({...t,...changes},action,f));
 assert.throws(()=>returnPayload(t,action,{address_confirmed:false}));
 await submitReturn(async(path,opts)=>{assert.equal(opts.body.action,action);assert.ok(!('amount' in opts.body.payload));assert.ok(!('quantity' in opts.body.payload));assert.equal(opts.actionOtp,'123456');},t,action,'Confirmed address','123456','key',f);
});

test('returned refund sends only fingerprint and return ID, not amount or destination',async()=>{
 const t={...target,status:'INSPECTED',preferred_resolution:'REFUND',disposition_id:8,hold_quantity:0,refund_amount_paise:9250,captured_amount_paise:46900};const action=ACTIONS[5];
 assert.equal(action,'AUTHORIZE_RETURN_REFUND');assert.deepEqual(returnPayload(t,action,{amount:1,bank:'x'}),{return_id:4,expected_fingerprint:'a'.repeat(64)});
 for(const fields of [{preferred_resolution:'REPLACEMENT'},{refund_amount_paise:0},{refund_amount_paise:50000},{hold_quantity:1}])assert.throws(()=>returnPayload({...t,...fields},action));
 await submitReturn(async(path,opts)=>{assert.equal(opts.body.action,action);assert.deepEqual(opts.body.payload,returnPayload(t,action));assert.equal(opts.actionOtp,'123456');},t,action,'Return refund','123456','key');
});
