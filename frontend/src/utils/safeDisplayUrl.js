// Revalidate stored/legacy values at the display boundary. Do not decode and
// then navigate to an attacker-controlled URL; return only the validated input.
const unsafe = value => typeof value !== 'string' || !value || value.length > 2048 || /[\s\\<>"']/u.test(value) || Array.from(value).some(character => { const code = character.charCodeAt(0); return code < 32 || code === 127; });
export function safeInternalPath(value) {
  if (unsafe(value) || !value.startsWith('/') || value.startsWith('//')) return '';
  try {
    const decoded = decodeURIComponent(value);
    if (unsafe(decoded) || decoded.startsWith('//') || decoded.includes('%')) return '';
    const parsed = new URL(value, 'https://techgear.invalid');
    if (parsed.origin !== 'https://techgear.invalid' || parsed.pathname.startsWith('//')) return '';
    return value;
  } catch { return ''; }
}
export function safeHttpsUrl(value) {
  if (unsafe(value) || !/^https:\/\//i.test(value)) return '';
  try {
    const parsed = new URL(value);
    if (parsed.protocol !== 'https:' || !parsed.hostname || parsed.username || parsed.password) return '';
    // URL serialization may preserve quotes or backslashes in parts of the URL.
    return unsafe(parsed.href) ? '' : parsed.href;
  } catch { return ''; }
}
export const safeBannerImage = value => safeHttpsUrl(value);
export const safeHexColor = (value, fallback) => typeof value === 'string' && /^#[a-f0-9]{6}$/i.test(value) ? value : fallback;
