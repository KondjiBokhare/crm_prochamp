const rules = Object.freeze({
  ACTION_MFA_INVALID: {label:'Repeated invalid authenticator codes', severity:'HIGH', threshold:3},
  PERMISSION_DENIED: {label:'Repeated unauthorized access', severity:'HIGH', threshold:5},
  ACTION_QUOTA_DENIED: {label:'Repeated action quota denials', severity:'MEDIUM', threshold:3},
  REFRESH_TOKEN_REUSE: {label:'Rotated refresh token reused; session revoked', severity:'HIGH', threshold:1},
  AUDIT_INTEGRITY_FAILED: {label:'Audit integrity failure', severity:'CRITICAL', threshold:1},
});

const positiveInteger = value => Number.isSafeInteger(value) && value > 0;
const validTime = value => typeof value === 'string' && /(?:Z|[+-]\d{2}:\d{2})$/.test(value) && Number.isFinite(Date.parse(value));

export async function getStaffSecurityAlerts(request) {
  const data = await request('/api/crm/audit-logs/security-alerts/', {method:'GET'});
  if (!Array.isArray(data?.results) || data.results.length > 100 || typeof data.truncated !== 'boolean' || data.lookback_hours !== 24) {
    throw new Error('Invalid security alert response.');
  }
  const ids = new Set();
  const results = data.results.map(row => {
    const rule = row && Object.hasOwn(rules, row.kind) ? rules[row.kind] : null;
    if (!rule || !positiveInteger(row.id) || ids.has(row.id) || row.severity !== rule.severity ||
        !positiveInteger(row.event_count) || row.event_count < rule.threshold ||
        !(positiveInteger(row.actor_id) || (row.actor_id === null && row.kind === 'AUDIT_INTEGRITY_FAILED')) ||
        !(row.actor_email === null || (typeof row.actor_email === 'string' && row.actor_email.length <= 254)) ||
        !validTime(row.window_start) || !validTime(row.last_seen) || Date.parse(row.last_seen) < Date.parse(row.window_start)) {
      throw new Error('Invalid security alert record.');
    }
    ids.add(row.id);
    return {id:row.id, label:rule.label, severity:rule.severity, count:row.event_count,
      actor:row.actor_id === null ? 'Organization integrity check' : row.actor_email || `Staff #${row.actor_id}`,
      lastSeen:row.last_seen};
  });
  return {results, truncated:data.truncated};
}
