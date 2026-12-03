// Export only the explicitly authorized backend response. Never send OTP in JSON.
export const AUDIT_EXPORT_LIMIT = 500;

export async function requestAuditExport(request, rows, otp) {
  if (typeof request !== 'function' || !Array.isArray(rows) || rows.length < 1 || rows.length > AUDIT_EXPORT_LIMIT) {
    throw new Error('Select 1–500 audit records before exporting.');
  }
  if (!/^[0-9]{6}$/.test(otp)) throw new Error('Enter a fresh six-digit authenticator code.');
  const ids = rows.map(row => {
    const value = String(row.id ?? '');
    if (!/^[1-9][0-9]*$/.test(value) || !Number.isSafeInteger(Number(value))) throw new Error('Invalid audit record ID.');
    return Number(value);
  });
  if (new Set(ids).size !== ids.length) throw new Error('Duplicate audit record IDs.');
  const payload = await request('/api/crm/audit-logs/export/', {method:'POST', body:{ids}, actionOtp:otp});
  if (!Array.isArray(payload?.results) || payload.results.length !== ids.length ||
      payload.results.some((row, i) => row?.id !== ids[i])) throw new Error('Invalid audit export response.');
  return payload.results;
}

export function auditCsvCell(value) {
  let text = String(value ?? '');
  // Quoting alone does not prevent Excel from interpreting a formula.
  if (/^[\s\uFEFF]*[=+\-@]/u.test(text) || /^[\t\r\n]/.test(text)) text = "'" + text;
  return `"${text.replace(/"/g, '""')}"`;
}

export function auditCsv(rows) {
  const header = ['Timestamp','User','Action','Entity type','Entity ID','Description','IP address'];
  return [header, ...rows.map(row => [row.created_at, row.user_email ?? 'System / deleted user', row.action,
    row.entity_type, row.entity_id, row.description, row.ip_address])]
    .map(row => row.map(auditCsvCell).join(',')).join('\r\n');
}
