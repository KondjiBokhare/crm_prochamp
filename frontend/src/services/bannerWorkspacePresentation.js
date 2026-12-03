import { promotionPayload } from './promotionApproval.js';

// Only presentation: keep the existing payload builder and server policy authoritative.
export function bannerSubmissionBlocker({ proposed, action, target, form, allowed = [], decision, note = '', otp = '', busy }) {
  if (busy) return 'Submission in progress.';
  if (proposed) {
    try { promotionPayload('banners', action, target, form); }
    catch (error) { return error.message || 'Complete the banner details.'; }
  } else if (!allowed.includes(decision)) return 'Choose an available decision.';
  if (note.trim().length < 10) return 'Enter a reason of at least 10 characters.';
  if (note.length > 500) return 'Reason must be at most 500 characters.';
  if (!/^\d{6}$/.test(otp)) return 'Enter the six-digit authenticator code.';
  return '';
}

export function bannerNeedsPager(data, page) {
  return page > 1 || Boolean(data?.next);
}

export function bannerPreviewColors(details = {}) {
  const safe = (value, fallback) => /^#[a-f0-9]{6}$/i.test(value || '') ? value : fallback;
  return { backgroundColor: safe(details.background_color, '#26364d'), color: safe(details.text_color, '#ffffff') };
}
