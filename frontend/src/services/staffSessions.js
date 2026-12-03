const uuid = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
function path(id) {
  if (!/^[1-9]\d{0,18}$/.test(String(id))) throw new Error('Invalid staff identifier.');
  return `/api/auth/staff/${id}/sessions/`;
}
export async function listStaffSessions(request, id) {
  const data = await request(path(id), {method:'GET'});
  if (!Array.isArray(data?.results) || data.results.length > 100 || typeof data.truncated !== 'boolean') throw new Error('Invalid session response.');
  const ids = new Set();
  for (const row of data.results) {
    if (!row || typeof row.id !== 'string' || !uuid.test(row.id) || ids.has(row.id) || typeof row.mfa_verified !== 'boolean' ||
        !Number.isFinite(Date.parse(row.created_at)) || !Number.isFinite(Date.parse(row.expires_at)) || Date.parse(row.created_at) > Date.parse(row.expires_at)) throw new Error('Invalid session record.');
    ids.add(row.id);
  }
  return data;
}
export async function revokeStaffSession(request, id, sessionId, reason, otp) {
  if (sessionId !== null && (typeof sessionId !== 'string' || !uuid.test(sessionId))) throw new Error('Invalid session identifier.');
  if (typeof reason !== 'string' || reason.trim().length < 10 || reason.trim().length > 300 || /[\p{C}]/u.test(reason)) throw new Error('Enter a plain-text reason of 10–300 characters.');
  if (typeof otp !== 'string' || !/^\d{6}$/.test(otp)) throw new Error('Enter a fresh six-digit authenticator code.');
  const result = await request(path(id), {method:'POST',body:{session_id:sessionId,reason:reason.trim()},actionOtp:otp});
  if (!Number.isSafeInteger(result?.revoked) || result.revoked < 0) throw new Error('Revocation result could not be verified. Refresh sessions.');
  return result;
}
