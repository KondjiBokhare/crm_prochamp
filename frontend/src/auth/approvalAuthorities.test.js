import test from 'node:test';
import assert from 'node:assert/strict';
import {eligibleApprovalModule,isCrossDepartment,newCrossDepartmentAssignments,departmentChangePayload} from './approvalAuthorities.js';

test('operations coupon and finance final approval are explicit eligible cross-department grants',()=>{
  assert.equal(eligibleApprovalModule('OPERATIONS','coupons'),true);
  assert.equal(isCrossDepartment('OPERATIONS','coupons'),true);
  assert.equal(isCrossDepartment('FINANCE','coupons'),true);
  assert.equal(isCrossDepartment('MARKETING','coupons'),false);
});
test('unimplemented modules keep their department restrictions and privileged accounts cannot receive a grant',()=>{
  assert.equal(eligibleApprovalModule('OPERATIONS','campaigns'),true);
  assert.equal(eligibleApprovalModule('MARKETING','campaigns'),true);
  assert.equal(eligibleApprovalModule('OPERATIONS','banners'),false);
  for(const role of ['ADMIN','PLATFORM_ADMIN','PLATFORM_SECURITY_OFFICER','CUSTOMER','__proto__'])assert.equal(eligibleApprovalModule(role,'coupons'),false);
  assert.equal(eligibleApprovalModule('OPERATIONS','userManagement'),false);
});
test('confirmation is needed only for new or changed cross-department grants',()=>{
  const grants={coupons:'MAKER',products:'REVIEWER',inventory:'APPROVER'};
  assert.deepEqual(newCrossDepartmentAssignments('OPERATIONS',grants,{}),[['coupons','MAKER']]);
  assert.deepEqual(newCrossDepartmentAssignments('OPERATIONS',grants,{coupons:'MAKER'}),[]);
  assert.deepEqual(newCrossDepartmentAssignments('OPERATIONS',grants,{coupons:'REVIEWER'}),[['coupons','MAKER']]);
});
test('department transfer sends only old and new role and trimmed reason',()=>{
  assert.deepEqual(departmentChangePayload('OPERATIONS','MARKETING','  Team transfer  '),{role:'MARKETING',expected_role:'OPERATIONS',role_change_reason:'Team transfer'});
});
test('department transfer rejects invalid roles, same role and missing justification',()=>{
  for(const role of ['ADMIN','PLATFORM_ADMIN','CUSTOMER','OPERATIONS','unknown'])assert.throws(()=>departmentChangePayload('OPERATIONS',role,'Reason'));
  assert.throws(()=>departmentChangePayload('OPERATIONS','MARKETING','  '));
  assert.throws(()=>departmentChangePayload('OPERATIONS','MARKETING','x'.repeat(501)));
});
