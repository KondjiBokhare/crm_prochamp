import { ACTIONS, VIOLATIONS } from './reviewApproval.js';

// Presentation-only guards. The existing request service and backend remain authoritative.
export function reviewSubmissionBlocker({ target, action, violation, selected, allowed = [], decision, note = '', otp = '', busy }) {
  if (busy) return 'Submission in progress.';
  if (target) {
    if (!ACTIONS.includes(action) || !target.allowed_actions?.includes(action)) return 'Choose an eligible moderation operation.';
    if (action === 'WITHHOLD_REVIEW' && !VIOLATIONS.includes(violation)) return 'Choose a content-policy violation.';
  } else if (!selected || !allowed.includes(decision)) return 'Choose an available approval decision.';
  const minimum = target ? 10 : 1;
  if (note.trim().length < minimum) return `Enter a reason of at least ${minimum} character${minimum === 1 ? '' : 's'}.`;
  if (note.length > 500) return 'Reason must be at most 500 characters.';
  if (!/^\d{6}$/.test(otp)) return 'Enter the six-digit authenticator code.';
  return '';
}
