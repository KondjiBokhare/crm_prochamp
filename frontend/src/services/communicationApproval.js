import { dispatchOptions, textProblem, validOtp } from './communicationValidation.js';
const BASE = '/api/crm/approvals/communications/';
export async function communicationPolicy(request) {
  const p = await request(`${BASE}capabilities/`);
  if (p?.enabled !== true || ![null,'MAKER','REVIEWER','APPROVER'].includes(p.stage)) throw new Error('Communication approval policy unavailable.');
  return p;
}
export async function communicationQueue(request, page) {
  const data = await request(`${BASE}?page=${encodeURIComponent(page)}`);
  if (!Array.isArray(data?.results)) throw new Error('Invalid communication queue.');
  return data;
}
export function communicationProposal(input, reason, otp) {
  const error = textProblem(reason, 'Business reason', 10, 500, true);
  if (error) throw new Error(error);
  return {action:'PUBLISH_COMMUNICATION', payload:dispatchOptions(input, otp).body, reason:reason.trim()};
}
export function submitCommunication(request, body, otp, key) {
  if (!validOtp(otp) || !key || body.action !== 'PUBLISH_COMMUNICATION') throw new Error('Fresh verification and request identity required.');
  return request(BASE, {method:'POST',body,actionOtp:otp,idempotencyKey:key});
}
export const communicationDecisions = (stage, status) => stage==='REVIEWER' && status==='PENDING_REVIEW' ? ['verify','reject'] : stage==='APPROVER' && status==='PENDING_APPROVAL' ? ['approve','reject'] : [];
export function decideCommunication(request, row, stage, decision, note, otp, key) {
  if (!Number.isSafeInteger(row?.id) || row.id < 1 || !communicationDecisions(stage,row.status).includes(decision) || !(Date.parse(row.expires_at)>Date.now())) throw new Error('Decision unavailable. Refresh the queue.');
  const error=textProblem(note,'Decision evidence',10,500,true);
  if(error || !validOtp(otp) || !key) throw new Error(error || 'Fresh verification and request identity required.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
