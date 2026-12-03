import test from "node:test";
import assert from "node:assert/strict";
import { readCategoryApprovalPolicy, listCategoryApprovals, submitCategoryApproval, allowedCategoryDecisions, decideCategoryApproval } from "./categoryApprovalService.js";

test("policy must explicitly come from backend; malformed policy fails closed", async () => {
  assert.deepEqual(await readCategoryApprovalPolicy(async path => {assert.equal(path, "/api/crm/approvals/categories/capabilities/"); return {enabled: true, stage: "MAKER"};}), {enabled: true, stage: "MAKER"});
  await assert.rejects(readCategoryApprovalPolicy(async () => ({})));
  await assert.rejects(readCategoryApprovalPolicy(async () => {throw new Error("offline");}));
});
test("queue pagination uses fixed local API path", async () => {
  await listCategoryApprovals(async path => {assert.equal(path, "/api/crm/approvals/categories/?page=2"); return {results: []};}, 2);
});
test("maker sends only category proposal and OTP header option", async () => {
  await submitCategoryApproval(async (path, options) => {assert.equal(path, "/api/crm/approvals/categories/"); assert.deepEqual(options, {method:"POST", body:{payload:{name:"Webcams",iconKey:"package",active:true},reason:"Needed"},actionOtp:"123456"});}, {name:" Webcams ",iconKey:"package",reason:" Needed ",otp:"123456"});
});
test("only the matching stage can decide", () => {
  assert.deepEqual(allowedCategoryDecisions("REVIEWER","PENDING_REVIEW"),["verify","reject"]);
  assert.deepEqual(allowedCategoryDecisions("APPROVER","PENDING_APPROVAL"),["approve","reject"]);
  for (const status of ["PENDING_REVIEW","PENDING_APPROVAL","APPLIED","REJECTED"]) assert.deepEqual(allowedCategoryDecisions("MAKER",status),[]);
  assert.deepEqual(allowedCategoryDecisions("APPROVER","PENDING_REVIEW"),[]);
  assert.throws(()=>decideCategoryApproval(()=>assert.fail(),{id:3,status:"PENDING_REVIEW"},"APPROVER","approve","note","123456"));
});
test("final decision targets approval endpoint, never direct creation", async () => {
  await decideCategoryApproval(async(path,opts)=>{assert.equal(path,"/api/crm/approvals/categories/7/decision/");assert.deepEqual(opts,{method:"POST",body:{decision:"approve",note:"Checked"},actionOtp:"123456"});}, {id:7,status:"PENDING_APPROVAL"},"APPROVER","approve"," Checked ","123456");
});

test("status proposal uses same approval queue and expected current status, never PATCH", async () => {
  const {submitCategoryStatusApproval} = await import("./categoryApprovalService.js");
  for (const active of [true,false]) await submitCategoryStatusApproval(async (path, options) => {
    assert.equal(path, "/api/crm/approvals/categories/");
    assert.deepEqual(options, {method:"POST",body:{action:"SET_STATUS",payload:{category_id:3,expected_active:active,active:!active},reason:"Visibility"},actionOtp:"123456"});
  },{category:{id:3,active},reason:" Visibility ",otp:"123456"});
  assert.throws(() => submitCategoryStatusApproval(() => assert.fail(),{category:{id:3},reason:"Visibility",otp:"123456"}));
});


test("write request identity survives retry but changes for new payload or intent", async () => {
  const {createWriteRequestIdentity} = await import("./writeRequestIdentity.js");
  let count = 0;
  const tracker = createWriteRequestIdentity(() => `key-${++count}`);
  assert.equal(tracker.keyFor("CREATE", ["Webcams", "Needed"]), "key-1");
  assert.equal(tracker.keyFor("CREATE", ["Webcams", "Needed"]), "key-1");
  assert.equal(tracker.keyFor("CREATE", ["Webcams", "Changed"]), "key-2");
  assert.equal(tracker.keyFor("DECIDE", [7, "approve"]), "key-3");
  tracker.clear();
  assert.equal(tracker.keyFor("DECIDE", [7, "approve"]), "key-4");
});
test("all category writes forward the supplied request ID", async () => {
  const {submitCategoryStatusApproval} = await import("./categoryApprovalService.js");
  const key = "c34f28a1-9c29-4d94-9b59-51d7763e471a";
  const request = async (path, options) => { assert.equal(options.idempotencyKey, key); assert.equal(options.actionOtp, "123456"); };
  await submitCategoryApproval(request, {name:"Webcams",iconKey:"package",reason:"Needed",otp:"123456",idempotencyKey:key});
  await submitCategoryStatusApproval(request, {category:{id:3,active:true},reason:"Visibility",otp:"123456",idempotencyKey:key});
  await decideCategoryApproval(request, {id:7,status:"PENDING_APPROVAL"}, "APPROVER", "approve", "Checked", "123456", key);
});
