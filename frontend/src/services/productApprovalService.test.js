import test from 'node:test';
import assert from 'node:assert/strict';
import {readProductApprovalPolicy,listProductApprovals,productProposal,submitProductApproval,allowedProductDecisions,decideProductApproval} from './productApprovalService.js';
import {createWriteRequestIdentity} from './writeRequestIdentity.js';
const form={name:' GPU ',sku:'SKU-1',brand:'Brand',category_id:'2',subcategory:'',price:'123.45',mrp:'',stock:'5',status:'Draft',images:'https://example.com/a.png',short_description:'',specs:'',highlights:'One\nTwo',tags:'gpu'};
test('policy validates maker category choices and rejects malformed or missing policy',async()=>{const policy={enabled:true,stage:'MAKER',categories:[{id:2,name:'GPU',active:true}]};assert.deepEqual(await readProductApprovalPolicy(async path=>{assert.equal(path,'/api/crm/approvals/products/capabilities/');return policy;}),policy);for(const data of [null,{enabled:true,stage:'OTHER'},{enabled:false,stage:'MAKER'},{enabled:true,stage:'MAKER',categories:[{id:'2',name:'GPU',active:true}]}])await assert.rejects(readProductApprovalPolicy(async()=>data));});
test('queue is scoped to products and validates response',async()=>{assert.deepEqual(await listProductApprovals(async path=>{assert.equal(path,'/api/crm/approvals/products/?page=2');return {results:[]};},2),{results:[]});await assert.rejects(listProductApprovals(async()=>({})));});
test('proposal allowlists fields and preserves decimal strings',()=>{const p=productProposal({...form,rating:5,organization_id:9});assert.equal(p.name,'GPU');assert.equal(p.price,'123.45');assert.equal(p.mrp,null);assert.equal(p.category_id,2);assert.equal(p.stock,5);assert.deepEqual(p.highlights,['One','Two']);assert.equal('rating' in p,false);assert.equal('organization_id' in p,false);});
test('proposal rejects invalid stock and image sources',()=>{for(const overrides of [{category_id:'0'},{stock:'100001'},{stock:'1.5'},{images:'data:image/png;base64,test'},{images:'https://user:pass@example.com/a.png'},{images:Array(6).fill('https://example.com/a').join('\n')}])assert.throws(()=>productProposal({...form,...overrides}));});
test('submit forwards only proposal, reason, OTP and request identity',async()=>{const p=productProposal(form);await submitProductApproval(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/products/');assert.deepEqual(opts,{method:'POST',body:{payload:p,reason:'needed'},actionOtp:'123456',idempotencyKey:'key'});},p,' needed ','123456','key');});
test('decision stages and endpoint are restricted',async()=>{assert.deepEqual(allowedProductDecisions('REVIEWER','PENDING_REVIEW'),['verify','reject']);assert.deepEqual(allowedProductDecisions('APPROVER','PENDING_REVIEW'),[]);assert.throws(()=>decideProductApproval(()=>assert.fail(),{id:2,status:'PENDING_REVIEW'},'APPROVER','approve','note','123456','key'));await decideProductApproval(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/products/2/decision/');assert.deepEqual(opts.body,{decision:'approve',note:'note'});assert.equal(opts.idempotencyKey,'key');},{id:2,status:'PENDING_APPROVAL'},'APPROVER','approve','note','123456','key');});
test('unchanged proposal retries keep key while changed intent rotates it',()=>{let count=0;const identity=createWriteRequestIdentity(()=>`key-${++count}`);const p=productProposal(form);assert.equal(identity.keyFor('MAKER',[p,'reason']),identity.keyFor('MAKER',[p,'reason']));assert.notEqual(identity.keyFor('MAKER',[p,'reason']),identity.keyFor('MAKER',[p,'changed']));});

import {readProductChangeTarget, productDetailsForm, productChangeProposal} from './productApprovalService.js';
const existing={id:9,updatedAt:'2026-12-01T10:20:30.123456Z',name:'GPU',brand:'Brand',category:'Hardware',status:'Active',images:['data:image/png;base64,legacy'],tags:[],highlights:[]};
const original=productDetailsForm(existing,[{id:2,name:'Hardware'}]);
test('edit payload includes only changed allowlisted fields and exact original version',()=>{
 const p=productChangeProposal('UPDATE_DETAILS',existing,original,{...original,name:'GPU 2',price:'1',stock:999,sku:'other'});
 assert.deepEqual(p,{product_id:9,expected_updated_at:existing.updatedAt,changes:{name:'GPU 2'}});
 assert.throws(()=>productChangeProposal('UPDATE_DETAILS',existing,original,original));
 assert.throws(()=>productChangeProposal('UPDATE_DETAILS',existing,original,{...original,images:'javascript:alert(1)'}));
});
test('status change is distinct and no-op rejected',()=>{
 assert.deepEqual(productChangeProposal('SET_STATUS',existing,original,{...original,status:'Inactive'}),{product_id:9,expected_updated_at:existing.updatedAt,status:'Inactive'});
 assert.throws(()=>productChangeProposal('SET_STATUS',existing,original,original));
});
test('read exact product version and send explicit update action',async()=>{
 assert.deepEqual(await readProductChangeTarget(async path=>{assert.equal(path,'/api/crm/products/9/');return existing;},9),existing);
 await assert.rejects(readProductChangeTarget(async()=>({...existing,id:10}),9));
 const payload=productChangeProposal('SET_STATUS',existing,original,{...original,status:'Inactive'});
 await submitProductApproval(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/products/');assert.deepEqual(opts.body,{action:'SET_STATUS',payload,reason:'reason'});},payload,'reason','123456','key','SET_STATUS');
});

const priced = {...existing,price:'5000.00',mrp:'6000.00'};
const priceForm = productDetailsForm(priced,[{id:2,name:'Hardware'}]);
test('pricing proposal includes only exact canonical prices and version',()=>{
 assert.deepEqual(productChangeProposal('SET_PRICE',priced,priceForm,{...priceForm,price:'4500.5',mrp:'6000',stock:999,sku:'INJECT'}),{product_id:9,expected_updated_at:priced.updatedAt,price:'4500.50',mrp:'6000.00'});
 assert.deepEqual(productChangeProposal('SET_PRICE',priced,priceForm,{...priceForm,mrp:''}),{product_id:9,expected_updated_at:priced.updatedAt,price:'5000.00',mrp:null});
});
test('pricing rejects invalid decimals, no-op and MRP below selling price',()=>{
 for(const changed of [{price:'0'},{price:'-1'},{price:'1.001'},{price:'1e3'},{price:'10000000000'},{mrp:'4999'},{price:'5000',mrp:'6000.0'},{price:''}]) assert.throws(()=>productChangeProposal('SET_PRICE',priced,priceForm,{...priceForm,...changed}));
});
test('pricing sends dedicated action and allows correcting legacy zero price',async()=>{
 const legacy={...priced,price:'0.00'};
 const payload=productChangeProposal('SET_PRICE',legacy,priceForm,{...priceForm,price:'4500'});
 await submitProductApproval(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/products/');assert.deepEqual(opts.body,{action:'SET_PRICE',payload,reason:'price update'});},payload,'price update','123456','key','SET_PRICE');
});
