const BASE = '/api/crm/approvals/storefront-settings/';
export const PUBLISH = 'PUBLISH_STOREFRONT_SETTINGS';
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value);
const fingerprint = value => typeof value === 'string' && /^[a-f0-9]{64}$/.test(value);
export const safeRasterLogo = value => typeof value === 'string' && value.length <= 165000 && /^data:image\/(jpeg|png|webp);base64,[A-Za-z0-9+/]+={0,2}$/.test(value);

export async function settingsSnapshot(request) {
  const result = await request(`${BASE}snapshot/`);
  if (typeof result?.enabled !== 'boolean' || ![null,'MAKER','REVIEWER','APPROVER'].includes(result.stage) || (!result.enabled && result.stage !== null) || !object(result.settings) || !fingerprint(result.fingerprint)) throw new Error('Invalid storefront settings policy.');
  return result;
}
export async function settingsQueue(request, page, history) {
  const result = await request(`${BASE}${history ? 'history/' : ''}?page=${page}`);
  if (!Array.isArray(result?.results)) throw new Error('Invalid storefront settings records.');
  return result;
}
export function settingsDecisions(stage, status) {
  return stage === 'REVIEWER' && status === 'PENDING_REVIEW' ? ['verify','reject'] : stage === 'APPROVER' && status === 'PENDING_APPROVAL' ? ['approve','reject'] : [];
}
export function settingsPayload(snapshot, details) {
  if (snapshot?.enabled !== true || snapshot.stage !== 'MAKER' || !fingerprint(snapshot.fingerprint) || !object(details)) throw new Error('Refresh the current settings before submitting.');
  return {expected_fingerprint:snapshot.fingerprint, details};
}
export const submitSettings = (request,payload,reason,otp,key) => request(BASE,{method:'POST',body:{action:PUBLISH,payload,reason:reason.trim()},actionOtp:otp,idempotencyKey:key});
export function decideSettings(request,row,stage,decision,note,otp,key) {
  if (!Number.isSafeInteger(row?.id) || row.id < 1 || !settingsDecisions(stage,row.status).includes(decision)) throw new Error('Decision not permitted.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
// Recursively compare objects; array order is meaningful. Never insert raw HTML.
function equal(a,b) {
  if (a === b) return true;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((v,i)=>equal(v,b[i]));
  if (object(a) && object(b)) return Object.keys(a).length === Object.keys(b).length && Object.keys(a).every(k=>Object.hasOwn(b,k)&&equal(a[k],b[k]));
  return false;
}
export function settingsChanges(before, after, prefix='') {
  if (equal(before,after)) return [];
  if ((object(before)||object(after)) && (before===undefined||object(before)) && (after===undefined||object(after))) {
    return [...new Set([...Object.keys(before||{}),...Object.keys(after||{})])].sort().flatMap(key=>settingsChanges(Object.hasOwn(before||{},key)?before[key]:undefined,Object.hasOwn(after||{},key)?after[key]:undefined,prefix?`${prefix}.${key}`:key));
  }
  return [{path:prefix,before,after}];
}
