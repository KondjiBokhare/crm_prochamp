import test from 'node:test';
import assert from 'node:assert/strict';
import { listStaffSessions, revokeStaffSession } from './staffSessions.js';
const id='12345678-1234-1234-1234-123456789abc';
const row={id,created_at:'2026-01-01T00:00:00Z',expires_at:'2026-01-08T00:00:00Z',mfa_verified:true};
test('session inventory uses tenant staff endpoint and rejects malformed records',async()=>{
  const data={results:[row],truncated:false};assert.equal(await listStaffSessions(async(path,opts)=>{assert.equal(path,'/api/auth/staff/1/sessions/');assert.deepEqual(opts,{method:'GET'});return data;},1),data);
  await assert.rejects(listStaffSessions(async()=>({results:[row,row],truncated:false}),1),/Invalid session record/);
  await assert.rejects(listStaffSessions(async()=>data,'../2'),/Invalid staff/);
});
test('revocation sends fresh OTP as auth client header option and exact scoped payload',async()=>{
  await revokeStaffSession(async(path,opts)=>{assert.equal(path,'/api/auth/staff/1/sessions/');assert.deepEqual(opts,{method:'POST',body:{session_id:id,reason:'Suspected compromise'},actionOtp:'123456'});return {revoked:1};},1,id,'Suspected compromise','123456');
});
test('all-session revocation requires explicit null and rejects invalid reason or OTP',async()=>{
  const request=async(_path,opts)=>{assert.equal(opts.body.session_id,null);return {revoked:2};};
  assert.equal((await revokeStaffSession(request,1,null,'Suspected compromise','123456')).revoked,2);
  for(const [reason,otp] of [['short','123456'],['Suspected compromise','12345'],['Hidden\u0000 characters','123456']]) await assert.rejects(revokeStaffSession(()=>assert.fail('unexpected request'),1,null,reason,otp));
});
