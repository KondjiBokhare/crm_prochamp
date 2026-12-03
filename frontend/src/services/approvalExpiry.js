// Client-side presentation guard only; the server remains authoritative.
export function isApprovalExpired(expiresAt, now) {
  const deadline = typeof expiresAt === "string" ? Date.parse(expiresAt) : NaN;
  return !Number.isFinite(deadline) || !Number.isFinite(now) || deadline <= now;
}

// Event-time guard: call only when handling a submitted action, never during render.
export function hasApprovalDeadlinePassed(expiresAt) {
  return isApprovalExpired(expiresAt, Date.now());
}
