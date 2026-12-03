const BASE = '/api/crm/approvals/segments/';
export const SEGMENT_RULES = Object.freeze({ all: 'Active customers', 'high-value': 'Lifetime spend ≥ ₹50,000', repeat: 'At least two eligible orders', inactive: 'Inactive customers', new: 'Lead lifecycle stage' });
export async function segmentPolicy(request) {
  const value = await request(`${BASE}capabilities/`);
  if (typeof value?.enabled !== 'boolean' || ![null, 'MAKER', 'REVIEWER', 'APPROVER'].includes(value.stage) || (!value.enabled && value.stage !== null)) throw new Error('Invalid segment approval policy.');
  return value;
}
export async function segmentQueue(request, page) {
  const result = await request(`${BASE}?page=${encodeURIComponent(page)}`);
  if (!Array.isArray(result?.results)) throw new Error('Invalid segment approval queue.');
  return result;
}
export function segmentPayload(form) {
  const name = String(form.name || '').trim(), description = String(form.description || '').trim();
  if (!name || name.length > 150 || description.length > 1000 || !Object.hasOwn(SEGMENT_RULES, form.rule) || !['Active','Inactive'].includes(form.status)) throw new Error('Enter valid segment details.');
  return {name, description, rule: form.rule, is_active: form.status === 'Active'};
}
export const segmentDecisions = (stage, status) => stage === 'REVIEWER' && status === 'PENDING_REVIEW' ? ['verify','reject'] : stage === 'APPROVER' && status === 'PENDING_APPROVAL' ? ['approve','reject'] : [];
export function submitSegment(request, payload, reason, otp, key) {
  return request(BASE,{method:'POST',body:{action:'CREATE_SEGMENT',payload,reason:reason.trim()},actionOtp:otp,idempotencyKey:key});
}
export function decideSegment(request, row, stage, decision, note, otp, key) {
  if (!Number.isSafeInteger(row?.id) || row.id < 1 || !segmentDecisions(stage,row.status).includes(decision)) throw new Error('Decision not permitted.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
