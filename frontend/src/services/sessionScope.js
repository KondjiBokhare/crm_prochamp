// Client-side race guards only. JWT signatures/authority are checked by Django.
export function sessionScope(token) {
  try {
    if (typeof token !== 'string') return null;
    if (token.startsWith('scope:')) {
      const values = JSON.parse(token.slice(6));
      return Array.isArray(values) && values.length === 2 && values.every(v => typeof v === 'string' && v.length > 0) && JSON.stringify(values) === token.slice(6) ? JSON.stringify(values) : null;
    }
    const parts = token.split('.');
    if (parts.length !== 3) return null;
    const payload = JSON.parse(atob(parts[1].replace(/-/g, '+').replace(/_/g, '/')));
    return typeof payload.sub === 'string' && typeof payload.sid === 'string' && payload.sub && payload.sid
      ? JSON.stringify([payload.sub, payload.sid]) : null;
  } catch { return null; }
}

export function sameSession(a, b) {
  const scope = sessionScope(a);
  return scope !== null && scope === sessionScope(b);
}

// Deduplicate only the exact token, not requests from a different login.
// Commit the rotated pair before releasing waiters; a late response must never
// resurrect a logged-out session or overwrite a different account's tokens.
export function createScopedRefresh({read, write, rotate}) {
  const pending = new Map();
  return function refresh(expected) {
    const current = read();
    if (!sameSession(expected, current.refresh)) return Promise.reject(new Error('Session changed. Sign in again.'));
    const old = current.refresh;
    if (pending.has(old)) return pending.get(old);
    const promise = Promise.resolve().then(() => {
      if (read().refresh !== old) throw new Error('Session changed before refresh.');
      return rotate(old);
    }).then(pair => {
      if (read().refresh !== old || !sameSession(old, pair?.refresh) || !sameSession(old, pair?.access)) {
        throw new Error('Session changed during refresh. Sign in again.');
      }
      write(pair);
      return pair;
    }).finally(() => pending.delete(old));
    pending.set(old, promise);
    return promise;
  };
}
