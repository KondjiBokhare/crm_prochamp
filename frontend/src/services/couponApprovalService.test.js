import test from 'node:test';
import assert from 'node:assert/strict';
import {blankCoupon,couponProposal,couponForm,readCouponPolicy,listCouponTargets,submitCoupon,decideCoupon,couponDecisions,couponValidation,couponLocalInput,couponLocalToIso,couponProofError} from './couponApprovalService.js';
const now=Date.parse('2026-12-02T00:00:00Z');
const form={...blankCoupon(),code:'tech10',name:'Weekend',ends_at:'2026-12-10T00:00:00Z'};
const target={...couponProposal('CREATE',form,null,now),id:3,updated_at:'2026-12-02T00:00:00.123456Z',used_count:2};
test('create uses canonical exact money and allowlist',()=>{const p=couponProposal('CREATE',{...form,used_count:999,organization_id:4},null,now);assert.equal(p.code,'TECH10');assert.equal(p.value,'10.00');assert.equal(p.max_discount,'500.00');assert.equal(p.is_active,false);assert.equal('used_count' in p,false);assert.equal('organization_id' in p,false);});
test('reject invalid discounts, usage and expiry',()=>{for(const change of [{value:'101'},{max_discount:''},{usage_limit:'201'},{usage_limit:'0'},{ends_at:'2027-06-01T00:00:00Z'},{value:'1.001'},{code:'bad code'}])assert.throws(()=>couponProposal('CREATE',{...form,...change},null,now));});
test('fixed amount has no separate cap',()=>{assert.equal(couponProposal('CREATE',{...form,discount_type:'FIXED',value:'100'},null,now).max_discount,null);});
test('edit preserves original version and excludes identity/status/used count',()=>{const p=couponProposal('UPDATE_DETAILS',{...couponForm(target),name:'New'},target,now);assert.equal(p.expected_updated_at,target.updated_at);assert.equal(p.terms.name,'New');for(const key of ['code','is_active','used_count'])assert.equal(key in p.terms,false);});
test('disable or enable is independent and rejects no-op',()=>{assert.deepEqual(couponProposal('SET_STATUS',{is_active:true},target,now),{coupon_id:3,expected_updated_at:target.updated_at,is_active:true});assert.throws(()=>couponProposal('SET_STATUS',{is_active:false},target,now));});
test('policy fails closed and catalogue uses tenant API',async()=>{await assert.rejects(readCouponPolicy(async()=>({enabled:false,stage:'MAKER'})));assert.deepEqual(await readCouponPolicy(async()=>({enabled:true,stage:'REVIEWER'})),{enabled:true,stage:'REVIEWER'});assert.deepEqual(await listCouponTargets(async path=>{assert.equal(path,'/api/crm/coupons/?search=TECH');return [target];},'TECH'),[target]);});
test('approval requests carry OTP and identity; wrong stage denied',async()=>{const payload=couponProposal('CREATE',form,null,now);await submitCoupon(async(path,opt)=>{assert.equal(path,'/api/crm/approvals/coupons/');assert.deepEqual(opt.body,{action:'CREATE',payload,reason:'plan'});assert.equal(opt.actionOtp,'123456');assert.equal(opt.idempotencyKey,'key');},'CREATE',payload,'plan','123456','key');assert.deepEqual(couponDecisions('APPROVER','PENDING_REVIEW'),[]);assert.throws(()=>decideCoupon(()=>{throw Error('must not call');},{id:1,status:'PENDING_REVIEW'},'APPROVER','approve','note','123456','key'));});

test('financial exposure is calculated in paise with actionable limits',()=>{
  const result=couponValidation('CREATE',{...form,max_discount:'1500',usage_limit:'100'},null,now);
  assert.equal(result.exposurePaise,15000000);assert.equal(result.maxUses,66);assert.match(result.errors.usage_limit,/66/);
  assert.equal(couponValidation('CREATE',{...form,max_discount:'800',usage_limit:'100'},null,now).exposurePaise,8000000);
  assert.equal(couponValidation('CREATE',{...form,max_discount:'',usage_limit:'100'},null,now).exposurePaise,null);
});
test('strict input validation rejects malformed codes, markup, amounts and usage',()=>{
  for(const changes of [{code:'ß'},{code:"x' OR 1=1"},{name:'<script>'},{name:'bad\u200bname'},{value:'1e2'},{value:'1.001'},{usage_limit:'1.0'},{usage_limit:'1e2'},{min_order_value:'-1'}])assert.throws(()=>couponProposal('CREATE',{...form,...changes},null,now));
  assert.equal(couponProposal('CREATE',{...form,name:"O’Reilly's Festival –".replace('–','-')},null,now).name,"O’Reilly's Festival -");
});
test('reject invalid dates and timezone-less strings; preserve explicit timestamps',()=>{
  for(const ends_at of ['test@test.com','2026-12-10','2026-12-10T00:00','2026-12-32T00:00:00Z','2027-02-30T00:00:00Z','2026-12-10T24:00:00Z','2026-12-10T00:00:00+05:99'])assert.throws(()=>couponProposal('CREATE',{...form,ends_at},null,now));
  const instant='2026-12-10T00:00:00+05:30';assert.equal(couponProposal('CREATE',{...form,ends_at:instant},null,now).ends_at,instant);
});
test('datetime picker round-trips local time to an explicit UTC instant',()=>{
  const instant='2026-12-10T00:00:15.000Z';assert.equal(couponLocalToIso(couponLocalInput(instant)),instant);
  assert.equal(couponLocalToIso(''),'');assert.throws(()=>couponProposal('CREATE',{...form,ends_at:couponLocalToIso('2026-12-32T00:00')},null,now));
});
test('proof requires bounded plain text and six ASCII digits',()=>{
  assert.equal(couponProofError('Customer’s campaign\nApproved budget','123456'),'');
  for(const [note,otp] of [['','123456'],['bad\u0000text','123456'],['x'.repeat(501),'123456'],['valid','12345'],['valid','123456\n']])assert.ok(couponProofError(note,otp));
});
