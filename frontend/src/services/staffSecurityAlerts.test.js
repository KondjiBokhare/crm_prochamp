import test from 'node:test';
import assert from 'node:assert/strict';
import {getStaffSecurityAlerts} from './staffSecurityAlerts.js';
const row = {id:1, kind:'ACTION_MFA_INVALID', severity:'HIGH', actor_id:5, actor_email:'staff@example.com', event_count:3, window_start:'2026-12-03T00:00:00Z', last_seen:'2026-12-03T00:01:00Z'};
const response = results => ({results, truncated:false, lookback_hours:24});
test('security alerts request own tenant endpoint with no filters', async()=>{
  const data = await getStaffSecurityAlerts(async(path, options)=>{assert.equal(path,'/api/crm/audit-logs/security-alerts/'); assert.deepEqual(options,{method:'GET'}); return response([row]);});
  assert.equal(data.results[0].actor,'staff@example.com'); assert.equal(data.results[0].severity,'HIGH');
});
test('security alerts distinguish empty and system integrity events',async()=>{
  assert.deepEqual(await getStaffSecurityAlerts(async()=>response([])), {results:[],truncated:false});
  const data = await getStaffSecurityAlerts(async()=>response([{...row,kind:'AUDIT_INTEGRITY_FAILED',severity:'CRITICAL',event_count:1,actor_id:null,actor_email:null}]));
  assert.equal(data.results[0].actor,'Organization integrity check');
});
test('security alert malformed responses fail closed',async()=>{
  for(const data of [null, {}, response([row,row]), response([{...row,severity:'LOW'}]), response([{...row,event_count:2}]), response([{...row,kind:'toString'}]), response([{...row,last_seen:'bad'}]), response([{...row,actor_id:null}])]) await assert.rejects(getStaffSecurityAlerts(async()=>data),/Invalid security alert/);
});
