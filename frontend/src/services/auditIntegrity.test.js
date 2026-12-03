import test from 'node:test';
import assert from 'node:assert/strict';
import { requestAuditIntegrity } from './auditIntegrity.js';
const base = {status:'VERIFIED',reason:'OK',record_count:5,verified_count:5,checked_at:'2026-12-03T00:00:00Z'};

test('audit integrity check requests only authenticated tenant endpoint without tenant parameters', async () => {
  assert.deepEqual(await requestAuditIntegrity(async (path, options) => {
    assert.equal(path, '/api/crm/audit-logs/integrity/');
    assert.deepEqual(options, {method:'POST',body:{}});
    return base;
  }), {status:'VERIFIED',reason:'OK',count:5,checked:5,checkedAt:base.checked_at});
});
test('audit integrity accepts failure, empty and over-limit as distinct states', async () => {
  for (const result of [{status:'FAILED',reason:'COUNT_MISMATCH',record_count:4,verified_count:0},{status:'EMPTY',reason:'NO_RECORDS',record_count:0,verified_count:0},{status:'LIMIT',reason:'FULL_CHECK_REQUIRED',record_count:10001,verified_count:0}]) {
    assert.equal((await requestAuditIntegrity(async()=>({...base,...result}))).status,result.status);
  }
});
test('audit integrity never labels partial, malformed or contradictory results verified', async () => {
  for (const result of [null,{}, {...base,verified_count:4},{...base,record_count:0,verified_count:0},{...base,record_count:'5'},{...base,checked_at:'unknown'},{...base,status:'toString'},{...base,status:'LIMIT',reason:'FULL_CHECK_REQUIRED'}]) {
    await assert.rejects(requestAuditIntegrity(async()=>result), /Invalid integrity/);
  }
});
