import test from 'node:test';
import assert from 'node:assert/strict';
import { auditCsv, auditCsvCell, requestAuditExport } from './auditExport.js';

test('audit export requires server authorization, only IDs and fresh OTP header', async () => {
  const result = await requestAuditExport(async (path, options) => {
    assert.equal(path, '/api/crm/audit-logs/export/');
    assert.deepEqual(options, {method:'POST', body:{ids:[12,3]}, actionOtp:'123456'});
    return {results:[{id:12},{id:3}]};
  }, [{id:'12',description:'untrusted'},{id:'3'}], '123456');
  assert.deepEqual(result, [{id:12},{id:3}]);
});
test('audit export rejects invalid, oversized or duplicate selections and invalid OTP', async () => {
  const unexpected = () => { throw new Error('Request must not run'); };
  for (const rows of [[], [{id:'1e2'}],[{id:'0'}],[{id:'9007199254740992'}],[{id:'1'},{id:'1'}],Array.from({length:501},(_,i)=>({id:i+1}))]) {
    await assert.rejects(requestAuditExport(unexpected, rows, '123456'), /audit record|Duplicate/);
  }
  await assert.rejects(requestAuditExport(unexpected, [{id:1}], '12345'), /authenticator/);
});
test('audit export rejects partial, reordered and malformed responses', async () => {
  for (const payload of [{results:[]},{results:[{id:2},{id:1}]},{results:[{id:'1'},{id:2}]},null]) {
    await assert.rejects(requestAuditExport(async()=>payload,[{id:1},{id:2}],'123456'),/Invalid audit export response/);
  }
});
test('audit CSV escapes quotes, delimiters and spreadsheet formula prefixes', () => {
  for (const value of ['=1+1',' +1','-2','@SUM(A1:A2)','\ttext','\rtext','\ntext','\uFEFF=1']) assert.equal(auditCsvCell(value),`"'${value}"`);
  assert.equal(auditCsvCell('Normal, "quoted"'), '"Normal, ""quoted"""');
  assert.match(auditCsv([{description:'=1+1'}]), /"'=1\+1"/);
});
