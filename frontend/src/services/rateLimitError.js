// Server hints are informational; Django/Redis remain the security boundary.
export function retryAfterSeconds(value, now = Date.now()) {
  if (typeof value !== "string" || !value.trim()) return null;
  const raw = value.trim();
  if (/^\d+$/.test(raw)) {
    const seconds = Number(raw);
    return Number.isSafeInteger(seconds) ? seconds : null;
  }
  // HTTP-date (IMF-fixdate), not permissive Date.parse of arbitrary text.
  if (!/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun), \d{2} [A-Za-z]{3} \d{4} \d{2}:\d{2}:\d{2} GMT$/.test(raw)) return null;
  const date = Date.parse(raw);
  return Number.isFinite(date) ? Math.max(0, Math.ceil((date - now) / 1000)) : null;
}

export function rateLimitError(error, response) {
  if (response.status !== 429) return error;
  const seconds = retryAfterSeconds(response.headers?.get("Retry-After"));
  error.retryAfterSeconds = seconds;
  const wait = seconds === null ? "Please try again later." : seconds === 0 ? "Please retry manually." : seconds < 60 ? `Try again in about ${seconds} second${seconds === 1 ? "" : "s"}.` : `Try again in about ${Math.ceil(seconds / 60)} minute${seconds <= 60 ? "" : "s"}.`;
  const message = error.message || "Too many requests.";
  error.message = seconds === null && /try again later/i.test(message) ? message : `${message} ${wait}`;
  return error;
}

export function isTransientSessionError(error) {
  return error?.status === 0 || error?.status === 429 || (error?.status >= 500 && error?.status <= 599);
}
