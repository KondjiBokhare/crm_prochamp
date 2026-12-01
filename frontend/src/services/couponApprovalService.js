const BASE='/api/crm/approvals/coupons/';
export const actions={CREATE:'Create coupon',UPDATE_DETAILS:'Edit coupon terms',SET_STATUS:'Enable / disable coupon'};
export const blankCoupon=()=>({code:'',name:'',discount_type:'PERCENT',value:'10',min_order_value:'0',max_discount:'500',starts_at:'',ends_at:'',usage_limit:'100',is_active:false});
export async function readCouponPolicy(request){const p=await request(`${BASE}capabilities/`);if(typeof p?.enabled!=='boolean'||!(p.stage===null||['MAKER','REVIEWER','APPROVER'].includes(p.stage))||(!p.enabled&&p.stage!==null))throw new Error('Coupon approval policy unavailable.');return p;}
export async function listCouponApprovals(request,page=1){const p=await request(`${BASE}?page=${page}`);if(!Array.isArray(p?.results))throw new Error('Invalid coupon queue.');return p;}
export async function listCouponTargets(request,search=''){const rows=await request(`/api/crm/coupons/?${new URLSearchParams({search})}`);if(!Array.isArray(rows)||!rows.every(r=>Number.isSafeInteger(r.id)&&r.id>0&&typeof r.code==='string'&&typeof r.is_active==='boolean'&&Number.isFinite(Date.parse(r.updated_at))))throw new Error('Invalid coupon list.');return rows;}
export function couponForm(row){const f=blankCoupon();for(const k of Object.keys(f))f[k]=typeof f[k]==='boolean'?row[k]===true:String(row[k]??'');return f;}
function money(v,positive=false){const s=String(v).trim();if(!/^\d{1,10}(?:\.\d{1,2})?$/.test(s)||(positive&&Number(s)<=0))throw new Error('Enter valid decimal amounts.');const [whole,fraction='']=s.split('.');return `${String(Number(whole))}.${fraction.padEnd(2,'0')}`;}
function dateValue(v,required=false){if(!v&&!required)return null;if(!v||!Number.isFinite(Date.parse(v)))throw new Error('Enter a valid expiry date and time.');return /(?:Z|[+-]\d{2}:\d{2})$/i.test(v)?v:new Date(v).toISOString();}
export function couponProposal(action,form,target=null,now=Date.now()){
  const identity=()=>{if(!target||!Number.isSafeInteger(target.id)||target.id<=0||!Number.isFinite(Date.parse(target.updated_at)))throw new Error('Select a current coupon.');return {coupon_id:target.id,expected_updated_at:target.updated_at};};
  if(action==='SET_STATUS'){if(typeof form.is_active!=='boolean'||target?.is_active===form.is_active)throw new Error('Choose a different status.');return {...identity(),is_active:form.is_active};}
  if(!['CREATE','UPDATE_DETAILS'].includes(action))throw new Error('Invalid operation.');
  const value=money(form.value,true),min_order_value=money(form.min_order_value||'0');
  if(!['PERCENT','FIXED'].includes(form.discount_type))throw new Error('Invalid discount type.');
  const max_discount=form.discount_type==='PERCENT'?money(form.max_discount,true):null;
  const cap=Number(max_discount??value),usage_limit=Number(form.usage_limit);
  if(!/^\d+$/.test(String(form.usage_limit))||!Number.isSafeInteger(usage_limit)||usage_limit<1||usage_limit>1000||cap>10000||Math.round(cap*100)*usage_limit>10000000||(form.discount_type==='PERCENT'&&Number(value)>100))throw new Error('Check discount and usage limits (₹10,000/use, ₹100,000 total, 1–1,000 uses).');
  const starts_at=dateValue(form.starts_at),ends_at=dateValue(form.ends_at,true);
  if(Date.parse(ends_at)<=now||Date.parse(ends_at)>now+90*86400000||(starts_at&&Date.parse(starts_at)>=Date.parse(ends_at)))throw new Error('Expiry must be within the next 90 days and after start.');
  const name=form.name.trim();if(!name||name.length>120)throw new Error('Enter coupon name.');
  const terms={name,discount_type:form.discount_type,value,min_order_value,max_discount,starts_at,ends_at,usage_limit};
  if(action==='UPDATE_DETAILS')return {...identity(),terms};
  const code=form.code.trim().toUpperCase();if(!/^[A-Z0-9_-]{1,32}$/.test(code))throw new Error('Use 1–32 letters, numbers, underscores or hyphens in code.');
  return {...terms,code,is_active:form.is_active===true};
}
export function submitCoupon(request,action,payload,reason,otp,key){if(!Object.hasOwn(actions,action))throw new Error('Unsupported coupon action.');return request(BASE,{method:'POST',body:{action,payload,reason:reason.trim()},actionOtp:otp,idempotencyKey:key});}
export function couponDecisions(stage,status){return stage==='REVIEWER'&&status==='PENDING_REVIEW'?['verify','reject']:stage==='APPROVER'&&status==='PENDING_APPROVAL'?['approve','reject']:[];}
export function decideCoupon(request,row,stage,decision,note,otp,key){if(!couponDecisions(stage,row.status).includes(decision)||!Number.isSafeInteger(row.id)||row.id<1)throw new Error('Decision unavailable.');return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});}
