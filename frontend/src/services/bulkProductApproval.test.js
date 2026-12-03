import test from 'node:test';
import assert from 'node:assert/strict';
import {parseBulkProductCsv,bulkValidationMessage} from './bulkProductApproval.js';
import {submitProductApproval} from './productApprovalService.js';
const header='name,sku,brand,category_id,price,stock,status';
const categories=[{id:1,name:'GPU',active:true},{id:2,name:'Inactive',active:false}];
const parse = rows=>parseBulkProductCsv(`${header}\n${rows}`,categories);
test('CSV quoted commas, escaped quotes, BOM and CRLF preserve data',()=>{
 const p=parseBulkProductCsv(`\uFEFF${header},short_description\r\n"GPU, 8GB",A,Brand,1,12.30,2,Active,"Line 1\nLine ""2"""`,categories);
 assert.equal(p[0].name,'GPU, 8GB');assert.equal(p[0].price,'12.30');assert.equal(p[0].short_description,'Line 1\nLine "2"');
});
test('rejects duplicate or extra headers and malformed quoting',()=>{
 for(const csv of [`${header},rating\nA,A,B,1,12,2,Draft,5`,`${header},sku\nA,A,B,1,12,2,Draft,B`,`${header}\n"A,A,B,1,12,2,Draft`,`${header}\nA,A,B,1,12`]) assert.throws(()=>parseBulkProductCsv(csv,categories));
});
test('rejects invalid rows and reports row numbers',()=>{
 assert.throws(()=>parse('A,A,B,1,12,2,Draft\nB,B,B,2,12,2,Active'),/Product row 2/);
 for(const row of ['A,A,B,1,0,2,Draft','A,A,B,1,1e3,2,Draft','A,A,B,1,12,-1,Draft','A,A,B,1,12,1.2,Draft'])assert.throws(()=>parse(row));
});
test('rejects case-insensitive duplicates and aggregate stock above cap',()=>{
 assert.throws(()=>parse('A,A,B,1,12,2,Draft\nB,a,B,1,12,2,Draft'),/Duplicate SKU/);
 assert.throws(()=>parse('A,A,B,1,12,60000,Draft\nB,B,B,1,12,60000,Draft'),/Total opening stock/);
});
test('rejects more than 100 rows and oversized files',()=>{
 assert.throws(()=>parse(Array.from({length:101},(_,i)=>`A,SKU${i},B,1,12,2,Draft`).join('\n')),/1–100/);
 assert.throws(()=>parseBulkProductCsv('a'.repeat(262145),categories),/256 KiB/);
});
test('bulk payload submits through approval endpoint with MFA and idempotency',async()=>{
 const products=parse('A,A,B,1,12,2,Draft');
 await submitProductApproval(async(path,opts)=>{assert.equal(path,'/api/crm/approvals/products/');assert.deepEqual(opts.body,{action:'BULK_CREATE',payload:{products},reason:'Batch'});assert.equal(opts.actionOtp,'123456');assert.equal(opts.idempotencyKey,'key');},{products},'Batch','123456','key','BULK_CREATE');
});
test('row validation errors are readable',()=>{assert.equal(bulkValidationMessage({payload:{errors:{products:{'2':{sku:['Duplicate']}}}}}),'Product row 2: sku: Duplicate');assert.equal(bulkValidationMessage({}),null);});
