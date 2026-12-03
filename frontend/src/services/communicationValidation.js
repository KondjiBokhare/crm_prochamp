const CHANNELS = ['In-app', 'Email', 'SMS'];
const CATEGORIES = ['Transactional', 'Support', 'Marketing', 'General'];
const TYPES = ['general', 'order', 'support', 'offer'];
const LINKS = ['', '/', '/products', '/orders', '/support'];
const ID = /^[1-9][0-9]{0,17}$/;
export const validOtp = value => typeof value === 'string' && /^[0-9]{6}$/.test(value);
export function textProblem(value, label, min, max, multiline = false) {
  if (typeof value !== 'string') return `Enter ${label}.`;
  const text = value.trim();
  if ([...text].length < min || [...text].length > max || !/[\p{L}\p{N}]/u.test(text)) return `${label}: enter meaningful text (${min}–${max} characters).`;
  const checked = multiline ? text.replace(/[\r\n\t]/g, '') : text;
  if (/[<>\p{C}]/u.test(checked)) return `${label}: use plain text without markup or hidden characters.`;
  return '';
}
export function templateProblems(form) {
  return [textProblem(form.name,'Template name',3,100),textProblem(form.subject,'Subject',1,160),textProblem(form.body,'Message',5,form.channel==='In-app'?2000:3000,true), !CHANNELS.includes(form.channel)&&'Choose a channel.', !CATEGORIES.includes(form.category)&&'Choose a category.', !['Active','Draft','Archived'].includes(form.status)&&'Choose a status.'].filter(Boolean);
}
export function composeProblems(form, otp, requireOtp, schedule, now = Date.now()) {
  return [textProblem(form.subject,'Subject',1,160),textProblem(form.body,'Message',5,form.channel==='In-app'?2000:3000,true), !CHANNELS.includes(form.channel)&&'Choose a channel.', !(form.audience==='all'||(typeof form.audience==='string'&&form.audience.startsWith('segment:')&&ID.test(form.audience.slice(8))))&&'Choose a valid audience.', !TYPES.includes(form.type)&&'Choose a message type.', !LINKS.includes(form.link)&&'Choose a permitted destination.', requireOtp&&form.templateId!==''&&form.templateId!=null&&!ID.test(String(form.templateId))&&'Choose a valid template.', schedule&&(!form.scheduledAt||!Number.isFinite(Date.parse(form.scheduledAt))||Date.parse(form.scheduledAt)<=now)&&'Choose a future schedule.', requireOtp&&!validOtp(otp)&&'Enter a fresh 6-digit authenticator code.'].filter(Boolean);
}
export function dispatchOptions(input, otp) {
  const problems=composeProblems(input,otp,true,Boolean(input.scheduledAt));
  if(problems.length) throw new Error(problems[0]);
  const {channel,subject,body,audience,templateId,type,link,scheduledAt}=input;
  return {method:'POST',body:{channel,subject:subject.trim(),body:body.trim(),audience,templateId,type,link,scheduledAt:scheduledAt?new Date(scheduledAt).toISOString():''},actionOtp:otp};
}
