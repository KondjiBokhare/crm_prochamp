import test from 'node:test';
import assert from 'node:assert/strict';
import { PAGE_PERMISSION_REGISTRY } from './roles.js';
import { approvalCoverage, eligibleLiveApprovalModules, recommendedPages, replaceSuggestedPages, singleModuleDraft } from './permissionRecommendations.js';

test('every recommendation is an actual non-admin page; unknown and privileged roles get no preset', () => {
  for (const role of ['OPERATIONS','SALES','SUPPORT','MARKETING','FINANCE','MANAGEMENT','ANALYST']) {
    const pages = recommendedPages(role);
    assert.ok(pages.length);
    assert.equal(new Set(pages).size, pages.length);
    assert.ok(pages.every(p => Object.hasOwn(PAGE_PERMISSION_REGISTRY,p) && !['userManagement','storefrontSettings','auditLogs'].includes(p)));
  }
  for (const role of ['ADMIN','CUSTOMER','ROOT_SUPERUSER','PLATFORM_ADMIN','__proto__','unknown']) assert.deepEqual(recommendedPages(role), []);
});
test('recommendations are not default grants and are returned independently', () => {
  const result = recommendedPages('OPERATIONS'); result.push('auditLogs');
  assert.ok(!recommendedPages('OPERATIONS').includes('auditLogs'));
});
test('replacing pages never grants a stage and removes grants outside the selected role and scope', () => {
  const draft = {role:'MARKETING',permissions:['products','coupons'],approvalAuthorities:{products:'MAKER',coupons:'REVIEWER'},name:'Test'};
  const result=replaceSuggestedPages(draft);
  assert.deepEqual(result.approvalAuthorities,{coupons:'REVIEWER'});
  assert.equal(result.name,'Test'); assert.deepEqual(draft.permissions,['products','coupons']);
  assert.deepEqual(replaceSuggestedPages({role:'OPERATIONS',approvalAuthorities:{}}).approvalAuthorities,{});
});
test('category, product, inventory, coupon and order fulfillment and shipment workspaces are implemented', () => {
  for (const role of ['OPERATIONS','SALES','SUPPORT','MARKETING','FINANCE','ANALYST','MANAGEMENT']) {
    const expected=['categories','products','inventory','coupons','orders','shipments','returns','support','productReviews','campaigns','banners','homepagePromotions','communications','storefrontSettings'];
    expected.splice(9,0,'leads','segments');
    assert.deepEqual(eligibleLiveApprovalModules(role),expected);
  }
  for (const role of ['ADMIN','CUSTOMER','PLATFORM_ADMIN','unknown']) assert.deepEqual(eligibleLiveApprovalModules(role),[]); assert.equal(approvalCoverage('coupons'),'Creation, terms and status'); assert.match(approvalCoverage('products'),/Creation, bulk, details, status/);
});
test('single-module preset on invite assigns only page access, never approval authority', () => {
  const form={role:'OPERATIONS',permissions:['orders'],approvalAuthorities:{}};
  assert.deepEqual(singleModuleDraft(form,'categories','APPROVER',false),{...form,permissions:['categories'],approvalAuthorities:{}});
});
test('single-module existing staff preset requires valid stage and eligible implemented module', () => {
  const form={role:'OPERATIONS',permissions:['orders','products'],approvalAuthorities:{products:'MAKER'}};
  assert.deepEqual(singleModuleDraft(form,'categories','REVIEWER',true),{...form,permissions:['categories'],approvalAuthorities:{categories:'REVIEWER'}});
  assert.deepEqual(singleModuleDraft(form,'coupons','APPROVER',true),{...form,permissions:['coupons'],approvalAuthorities:{coupons:'APPROVER'}});
  assert.deepEqual(singleModuleDraft(form,'campaigns','MAKER',true),{...form,permissions:['campaigns'],approvalAuthorities:{campaigns:'MAKER'}});
  assert.equal(singleModuleDraft(form,'categories','ADMIN',true),form);
  const marketing={...form,role:'MARKETING'};
  assert.deepEqual(singleModuleDraft(marketing,'products','MAKER',true),{...marketing,permissions:['products'],approvalAuthorities:{products:'MAKER'}});
});

test('storefront settings permission and stage require an explicit existing staff edit',()=>{
  const form={role:'MARKETING',permissions:['campaigns'],approvalAuthorities:{}};
  assert.ok(!recommendedPages('MARKETING').includes('storefrontSettings'));
  assert.equal(singleModuleDraft(form,'storefrontSettings','MAKER',false),form);
  assert.deepEqual(singleModuleDraft(form,'storefrontSettings','MAKER',true),{...form,permissions:['storefrontSettings'],approvalAuthorities:{storefrontSettings:'MAKER'}});
});
