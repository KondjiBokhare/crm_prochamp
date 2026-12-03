import test from 'node:test';
import assert from 'node:assert/strict';
import {settingsSnapshot,settingsPayload,settingsChanges,safeRasterLogo,settingsDecisions,submitSettings,decideSettings,PUBLISH} from './storefrontSettingsApproval.js';
const snapshot={enabled:true,stage:'MAKER',settings:{brand:{name:'Old'}},fingerprint:'a'.repeat(64)};
test('server policy must authorize a maker and provide a fresh revision',async()=>{
  assert.deepEqual(await settingsSnapshot(async()=>snapshot),snapshot);
  await assert.rejects(settingsSnapshot(async()=>({...snapshot,enabled:false})));
  await assert.rejects(settingsSnapshot(async()=>({...snapshot,fingerprint:'bad'})));
  assert.throws(()=>settingsPayload({...snapshot,stage:'APPROVER'},{}));
  assert.deepEqual(settingsPayload(snapshot,{brand:{name:'New'}}),{expected_fingerprint:snapshot.fingerprint,details:{brand:{name:'New'}}});
});
test('comparison includes missing fields, arrays and logo changes without confusing unchanged objects',()=>{
  const changes=settingsChanges({brand:{name:'Old',logoImage:'old'},footer:{links:[1,2]},unchanged:{x:1}}, {brand:{name:'New',logoImage:'new'},footer:{links:[2,1]},unchanged:{x:1},newField:true});
  assert.deepEqual(changes.map(x=>x.path),['brand.logoImage','brand.name','footer.links','newField']);
  assert.equal(changes[3].before,undefined);
  assert.deepEqual(settingsChanges({a:1,b:2},{b:2,a:1}),[]);
});
test('logo preview never loads external or active-content URLs',()=>{
  for(const v of ['https://evil.example/logo','javascript:alert(1)','data:image/svg+xml;base64,AAAA','data:image/png;base64,<html>',null]) assert.equal(safeRasterLogo(v),false);
  assert.equal(safeRasterLogo('data:image/webp;base64,AAAA'),true);
});
test('submission uses approval route and separate action OTP and idempotency headers',async()=>{
  const calls=[];const req=async(...args)=>{calls.push(args);return {id:1}};
  const payload=settingsPayload(snapshot,{brand:{name:'New'}});
  await submitSettings(req,payload,'  reason for publication  ','123456','key');
  assert.deepEqual(calls[0],['/api/crm/approvals/storefront-settings/',{method:'POST',body:{action:PUBLISH,payload,reason:'reason for publication'},actionOtp:'123456',idempotencyKey:'key'}]);
});
test('only reviewer verify/reject and approver approve/reject are available',()=>{
  const row={id:3,status:'PENDING_REVIEW'};const req=async()=>{throw new Error('Unexpected write')};
  assert.deepEqual(settingsDecisions('REVIEWER',row.status),['verify','reject']);
  assert.deepEqual(settingsDecisions('APPROVER','PENDING_APPROVAL'),['approve','reject']);
  assert.deepEqual(settingsDecisions('MAKER',row.status),[]);
  assert.throws(()=>decideSettings(req,row,'APPROVER','approve','note','123456','key'));
});
