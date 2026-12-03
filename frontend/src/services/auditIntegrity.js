const reasons = {
  VERIFIED: ['OK'], EMPTY: ['NO_RECORDS'], LIMIT: ['FULL_CHECK_REQUIRED'],
  FAILED: ['MISSING_HEAD', 'HEAD_OR_KEY_INVALID', 'COUNT_MISMATCH', 'CHAIN_LINK_MISMATCH', 'INVALID_RECORD', 'RECORD_DIGEST_MISMATCH', 'HEAD_MISMATCH'],
};

export async function requestAuditIntegrity(request) {
  const data = await request('/api/crm/audit-logs/integrity/', {method: 'POST', body: {}});
  const count = data?.record_count;
  const checked = data?.verified_count;
  if (!Object.hasOwn(reasons, data?.status) || !reasons[data.status].includes(data.reason) ||
      !Number.isSafeInteger(count) || count < 0 || !Number.isSafeInteger(checked) || checked < 0 || checked > count ||
      typeof data.checked_at !== 'string' || !Number.isFinite(Date.parse(data.checked_at)) ||
      (data.status === 'VERIFIED' && (checked !== count || count === 0)) ||
      (data.status === 'EMPTY' && count !== 0) ||
      (data.status === 'LIMIT' && (count <= 10000 || checked !== 0))) {
    throw new Error('Invalid integrity verification response.');
  }
  return {status: data.status, reason: data.reason, count, checked, checkedAt: data.checked_at};
}
