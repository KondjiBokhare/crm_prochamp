// A changed identity remounts account-bound forms and drops their local drafts.
// This is a UI isolation boundary, not a replacement for server authorization.
export function customerAccountScope(user) {
  if (!user) return "guest";
  return JSON.stringify([user.authProvider ?? null, user.role ?? null, user.id ?? null, user.email ?? null]);
}
