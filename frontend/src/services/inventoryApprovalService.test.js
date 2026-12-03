import test from 'node:test';
import assert from 'node:assert/strict';
import {readInventoryPolicy,listInventoryTargets,listInventoryApprovals,stockProposal,submitInventoryProposal,inventoryDecisions,decideInventoryProposal} from './inventoryApprovalService.js';
const target={id:9,name:'GPU',sku:'GPU1',stock:20,updated_at:'2026-12-01T10:20:30.123456Z'};
const form={movementType:'RESTOCK',direction:'ADD',quantity:'5'};
test('inventory approval policy fails closed',async()=>{
 assert.deepEqual(await readInventoryPolicy(async p=>{assert.equal(p,'/api/crm/approvals/inventory/capabilities/');return {enabled:true,stage:'MAKER'};}),{enabled:true,stage:'MAKER'});
 for(const data of [null,{enabled:true,stage:'ADMIN'},{enabled:false,stage:'MAKER'}])await assert.rejects(readInventoryPolicy(async()=>data));
});
test('inventory product search uses only inventory permission endpoint',async()=>{
 const result={count:1,results:[target]};assert.deepEqual(await listInventoryTargets(async p=>{assert.equal(p,'/api/crm/approvals/inventory/products/?search=GPU+1&page=2');return result;},'GPU 1',2),result);
 await assert.rejects(listInventoryTargets(async()=>({count:1,results:[{...target,updated_at:'bad'}]})));
});
test('stock proposal preserves exact version and allowlists fields',()=>{
 assert.deepEqual(stockProposal(target,{...form,stock_after:999,organization_id:1}),{payload:{product_id:9,expected_updated_at:target.updated_at,expected_stock:20,direction:'ADD',quantity:5,movement_type:'RESTOCK'},after:25,delta:5});
});
test('damage and exact count correctly preview signed delta',()=>{
 assert.equal(stockProposal(target,{movementType:'DAMAGE',direction:'REMOVE',quantity:'5'}).delta,-5);
 assert.equal(stockProposal(target,{movementType:'COUNT_CORRECTION',direction:'SET',quantity:'0'}).after,0);
});
test('invalid amount, no-op, excessive delta, negative stock and return bypass rejected',()=>{
 for(const f of [{quantity:''},{quantity:'0'},{quantity:'1.5'},{quantity:'10001'},{quantity:'21',direction:'REMOVE',movementType:'DAMAGE'},{quantity:'20',direction:'SET',movementType:'COUNT_CORRECTION'},{movementType:'RETURN'},{direction:'SET'}])assert.throws(()=>stockProposal(target,{...form,...f}));
});
test('inventory submission includes MFA and idempotency; never calls direct stock API',async()=>{
 const {payload}=stockProposal(target,form);await submitInventoryProposal(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/inventory/');assert.deepEqual(opts,{method:'POST',body:{action:'ADJUST_STOCK',payload,reason:'Invoice'},actionOtp:'123456',idempotencyKey:'key'});},payload,' Invoice ','123456','key');
});
test('queue and decision paths are inventory-scoped and stage restricted',async()=>{
 await listInventoryApprovals(async path=>{assert.equal(path,'/api/crm/approvals/inventory/?page=2');return {count:0,results:[]};},2);
 assert.deepEqual(inventoryDecisions('REVIEWER','PENDING_REVIEW'),['verify','reject']);assert.deepEqual(inventoryDecisions('APPROVER','PENDING_REVIEW'),[]);
 assert.throws(()=>decideInventoryProposal(()=>assert.fail(),{id:1,status:'PENDING_REVIEW'},'APPROVER','approve','note','123456','key'));
 await decideInventoryProposal(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/inventory/1/decision/');assert.equal(opts.body.decision,'approve');assert.equal(opts.idempotencyKey,'key');},{id:1,status:'PENDING_APPROVAL'},'APPROVER','approve','note','123456','key');
});
