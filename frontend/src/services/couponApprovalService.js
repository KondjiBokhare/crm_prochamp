const BASE='/api/crm/approvals/coupons/';
export const actions={CREATE:'Create coupon',UPDATE_DETAILS:'Edit coupon terms',SET_STATUS:'Enable / disable coupon'};
export const blankCoupon=()=>({code:'',name:'',discount_type:'PERCENT',value:'10',min_order_value:'0',max_discount:'500',starts_at:'',ends_at:'',usage_limit:'100',is_active:false});
export async function readCouponPolicy(request){const p=await request(`${BASE}capabilities/`);if(typeof p?.enabled!=='boolean'||!(p.stage===null||['MAKER','REVIEWER','APPROVER'].includes(p.stage))||(!p.enabled&&p.stage!==null))throw new Error('Coupon approval policy unavailable.');return p;}
export async function listCouponApprovals(request,page=1){const p=await request(`${BASE}?page=${page}`);if(!Array.isArray(p?.results))throw new Error('Invalid coupon queue.');return p;}
export async function listCouponTargets(request,search=''){const rows=await request(`/api/crm/coupons/?${new URLSearchParams({search})}`);if(!Array.isArray(rows)||!rows.every(r=>Number.isSafeInteger(r.id)&&r.id>0&&typeof r.code==='string'&&typeof r.is_active==='boolean'&&Number.isFinite(Date.parse(r.updated_at))))throw new Error('Invalid coupon list.');return rows;}
export function couponForm(row){const f=blankCoupon();for(const k of Object.keys(f))f[k]=typeof f[k]==='boolean'?row[k]===true:String(row[k]??'');return f;}
const CODE=/^[A-Za-z0-9_-]{1,32}$/u;
const NAME=/^[\p{L}\p{M}\p{N} .,&'’()+%/_₹-]{1,120}$/u;
const ISO=/^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.\d{1,6})?)?(Z|[+-]\d{2}:\d{2})$/u;
const DAY=86400000;
function exactMatch(pattern,value){const m=pattern.exec(value);return m?.[0]===value;}
function money(v,positive=false,wholeDigits=10){const s=String(v).trim();if(!exactMatch(new RegExp(`^\\d{1,${wholeDigits}}(?:\\.\\d{1,2})?$`),s)||(positive&&Number(s)<=0))throw new Error('Enter a valid decimal amount (up to two decimal places).');const [whole,fraction='']=s.split('.');return `${String(Number(whole))}.${fraction.padEnd(2,'0')}`;}
function dateValue(v,required=false){
  if(!v&&!required)return null;
  const m=typeof v==='string'&&ISO.exec(v);
  if(!m||m[0]!==v)throw new Error('Choose a valid date and time.');
  const [,y,mo,d,h,mi,sec='0',zone]=m;
  const days=new Date(Date.UTC(Number(y),Number(mo),0)).getUTCDate();
  if(Number(y)<1000||Number(mo)<1||Number(mo)>12||Number(d)<1||Number(d)>days||Number(h)>23||Number(mi)>59||Number(sec)>59||(zone!=='Z'&&(Number(zone.slice(1,3))>23||Number(zone.slice(4))>59))||!Number.isFinite(Date.parse(v)))throw new Error('Choose a real calendar date and time.');
  return v;
}
export function couponLocalInput(value){
  if(!value)return '';if(typeof value==='string'&&!ISO.test(value))return value;const d=new Date(value);if(!Number.isFinite(d.getTime()))return '';
  const pad=n=>String(n).padStart(2,'0');return `${d.getFullYear()}-${pad(d.getMonth()+1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`;
}
export function couponLocalToIso(value){
  if(!value)return '';const d=new Date(value);
  const canonical=value.length===16?`${value}:00`:value;
  if(!Number.isFinite(d.getTime())||couponLocalInput(d)!==canonical)return value;
  return d.toISOString();
}
export function couponProofError(note,otp){
  const text=typeof note==='string'?note.trim():'';
  if(!text||Array.from(text).length>500||/[\p{Cc}\p{Cf}\p{Cs}]/u.test(text.replace(/[\n\r\t]/g,'')))return 'Enter a business reason or decision note (1–500 characters, no hidden control characters).';
  if(!exactMatch(/^[0-9]{6}$/u,String(otp)))return 'Enter your fresh 6-digit authenticator code.';
  return '';
}
export function couponValidation(action,form,target=null,now=Date.now()){
  const errors={}, terms={};
  const identity=()=>{if(!target||!Number.isSafeInteger(target.id)||target.id<=0||!Number.isFinite(Date.parse(target.updated_at)))errors.target='Select a current coupon.';return target?{coupon_id:target.id,expected_updated_at:target.updated_at}:{};};
  if(action==='SET_STATUS'){const id=identity();if(typeof form.is_active!=='boolean'||target?.is_active===form.is_active)errors.is_active='Choose a different status.';return {errors,payload:{...id,is_active:form.is_active},exposurePaise:null,maxUses:null};}
  if(!['CREATE','UPDATE_DETAILS'].includes(action))return {errors:{action:'Invalid operation.'},payload:null,exposurePaise:null,maxUses:null};
  const id=action==='UPDATE_DETAILS'?identity():{};
  const code=String(form.code??'').trim(),name=String(form.name??'').trim();
  if(action==='CREATE'&&!exactMatch(CODE,code))errors.code='Use 1–32 ASCII letters, numbers, underscores or hyphens.';
  if(!exactMatch(NAME,name)||!/[\p{L}\p{N}]/u.test(name))errors.name='Enter a name (1–120 letters/numbers and ordinary punctuation).';
  terms.name=name;terms.discount_type=form.discount_type;
  if(!['PERCENT','FIXED'].includes(form.discount_type))errors.discount_type='Select a supported discount type.';
  for(const [field,raw,positive,digits] of [['value',form.value,true,8],['min_order_value',form.min_order_value||'0',false,10],...(form.discount_type==='PERCENT'?[['max_discount',form.max_discount,true,10]]:[])]){
    try{terms[field]=money(raw,positive,digits);}catch(e){errors[field]=e.message;}
  }
  if(form.discount_type!=='PERCENT')terms.max_discount=null;
  if(form.discount_type==='PERCENT'&&Number(terms.value)>100)errors.value='Percentage must be between 0.01 and 100.';
  const cap=Number(form.discount_type==='PERCENT'?terms.max_discount:terms.value),usage=Number(form.usage_limit);
  const capField=form.discount_type==='PERCENT'?'max_discount':'value';
  if(Number.isFinite(cap)&&cap>10000)errors[capField]='Maximum discount per use is ₹10,000.';
  if(!exactMatch(/^[0-9]+$/u,String(form.usage_limit))||!Number.isSafeInteger(usage)||usage<1||usage>1000)errors.usage_limit='Enter a whole number from 1 to 1,000.';
  terms.usage_limit=usage;
  const capPaise=Number.isFinite(cap)&&cap>0?Math.round(cap*100):null;
  const maxUses=capPaise===null?null:Math.min(1000,Math.floor(10000000/capPaise));
  const exposurePaise=capPaise!==null&&Number.isSafeInteger(usage)&&usage>=1&&usage<=1000?capPaise*usage:null;
  if(exposurePaise!==null&&exposurePaise>10000000&&!errors.usage_limit)errors.usage_limit=`Total exceeds ₹1,00,000. Maximum ${maxUses} uses at this discount.`;
  for(const field of ['starts_at','ends_at']){try{terms[field]=dateValue(form[field],field==='ends_at');}catch(e){errors[field]=e.message;}}
  if(terms.ends_at&&(Date.parse(terms.ends_at)<=now||Date.parse(terms.ends_at)>now+90*DAY||(terms.starts_at&&Date.parse(terms.starts_at)>=Date.parse(terms.ends_at))))errors.ends_at='Expiry must be in the next 90 days and after the start.';
  if(action==='CREATE'&&typeof form.is_active!=='boolean')errors.is_active='Select a valid status.';
  const payload=action==='UPDATE_DETAILS'?{...id,terms}:{...terms,code:code.toUpperCase(),is_active:form.is_active===true};
  return {errors,payload,exposurePaise,maxUses};
}
export function couponProposal(action,form,target=null,now=Date.now()){
  const {errors,payload}=couponValidation(action,form,target,now);
  if(Object.keys(errors).length)throw new Error(Object.values(errors)[0]);
  return payload;
}
export function submitCoupon(request,action,payload,reason,otp,key){if(!Object.hasOwn(actions,action))throw new Error('Unsupported coupon action.');return request(BASE,{method:'POST',body:{action,payload,reason:reason.trim()},actionOtp:otp,idempotencyKey:key});}
export function couponDecisions(stage,status){return stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];}
export function decideCoupon(request,row,stage,decision,note,otp,key){if(!couponDecisions(stage,row.status).includes(decision)||!Number.isSafeInteger(row.id)||row.id<1)throw new Error('Decision unavailable.');return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});}
