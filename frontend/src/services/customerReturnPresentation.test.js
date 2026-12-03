import test from 'node:test';
import assert from 'node:assert/strict';
import { refundPresentation, returnPresentation, formatRefundAmount } from './customerReturnPresentation.js';

test('uncertain refunds never appear processed', () => {
  for (const state of ['QUEUED', 'CREATING', 'PENDING', 'REVIEW', 'FAILED', '', undefined, 'constructor']) {
    const view = refundPresentation(state);
    assert.notEqual(view.tone, 'success');
    assert.ok(view.step < 2);
  }
  assert.equal(refundPresentation('PROCESSED').step, 2);
  assert.equal(refundPresentation('PROCESSED').tone, 'success');
});
test('return closure does not assert a successful refund', () => {
  assert.deepEqual(returnPresentation('CLOSED'), { title: 'Return closed', tone: 'neutral' });
  assert.equal(returnPresentation('REJECTED').tone, 'attention');
  assert.equal(returnPresentation('REFUND_PENDING').title, 'Refund pending');
  assert.equal(returnPresentation('toString').title, 'Status unavailable');
});
test('refund amount uses integer paise and Indian grouping without invented values', () => {
  assert.equal(formatRefundAmount(1000000), '₹10,000.00');
  assert.equal(formatRefundAmount(12345678), '₹1,23,456.78');
  for (const value of [undefined, null, -1, 0, 2.5, '1000000', NaN]) assert.equal(formatRefundAmount(value), 'Amount unavailable');
});
