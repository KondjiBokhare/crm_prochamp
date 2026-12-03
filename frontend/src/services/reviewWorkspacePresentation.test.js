import test from 'node:test';
import assert from 'node:assert/strict';
import { reviewSubmissionBlocker } from './reviewWorkspacePresentation.js';
const valid = { target: { allowed_actions: ['PUBLISH_REVIEW', 'WITHHOLD_REVIEW'], rating: 1 }, action: 'PUBLISH_REVIEW', note: 'Checked review evidence', otp: '123456' };
test('review submission guidance allows genuine low ratings and requires an eligible action', () => {
  assert.equal(reviewSubmissionBlocker(valid), '');
  assert.match(reviewSubmissionBlocker({ ...valid, action: 'INVALID' }), /eligible/);
  assert.match(reviewSubmissionBlocker({ ...valid, action: 'WITHHOLD_REVIEW', violation: 'LOW_RATING' }), /policy/);
  assert.equal(reviewSubmissionBlocker({ ...valid, action: 'WITHHOLD_REVIEW', violation: 'SPAM' }), '');
});
test('review submission guidance enforces note and OTP format without changing the API', () => {
  assert.match(reviewSubmissionBlocker({ ...valid, note: 'short' }), /10/);
  assert.match(reviewSubmissionBlocker({ ...valid, note: 'x'.repeat(501) }), /500/);
  assert.match(reviewSubmissionBlocker({ ...valid, otp: 'abcdef' }), /six-digit/);
  assert.match(reviewSubmissionBlocker({ ...valid, busy: true }), /progress/);
});
test('review decisions require a selected proposal and an available decision', () => {
  const input = { selected: { id: 1 }, allowed: ['verify', 'reject'], decision: 'verify', note: 'OK', otp: '123456' };
  assert.equal(reviewSubmissionBlocker(input), '');
  assert.match(reviewSubmissionBlocker({ ...input, allowed: [] }), /decision/);
  assert.match(reviewSubmissionBlocker({ ...input, selected: null }), /decision/);
});
