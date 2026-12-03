import { setImmediate } from "node:timers";
import test from "node:test";
import assert from "node:assert/strict";
import { startApprovalResource, visibleApprovalResource } from "./approvalResource.js";

const key = (page = 1, enabled = true) => ({ args: [page], scope: [page], enabled });
const settle = () => new Promise(resolve => setImmediate(resolve));

test("changed page, role or refresh identity immediately hides stale results", () => {
  const oldKey = key();
  const snapshot = { key: oldKey, data: ["old"], error: "" };
  assert.deepEqual(visibleApprovalResource(snapshot, oldKey).data, ["old"]);
  for (const next of [key(2), key(), key(1, false)]) {
    assert.equal(visibleApprovalResource(snapshot, next).data, null);
  }
});

test("disabled resources never load or publish", async () => {
  let calls = 0;
  startApprovalResource(() => { calls++; }, key(1, false), () => { calls++; });
  await settle();
  assert.equal(calls, 0);
});

test("cancelled request cannot overwrite newer response or publish a late error", async () => {
  let rejectOld;
  const results = [];
  const old = key(1), next = key(2);
  const cancel = startApprovalResource(() => new Promise((_, reject) => { rejectOld = reject; }), old, r => results.push(r));
  await settle();
  cancel();
  startApprovalResource(async page => [page], next, r => results.push(r));
  rejectOld(new Error("obsolete"));
  await settle();
  assert.deepEqual(results, [{ key: next, data: [2], error: "" }]);
});

test("cancelled successful completion is ignored", async () => {
  let resolveOld;
  const results = [];
  const cancel = startApprovalResource(() => new Promise(resolve => { resolveOld = resolve; }), key(), r => results.push(r));
  await settle();
  cancel(); resolveOld([1]); await settle();
  assert.deepEqual(results, []);
});

test("current failure clears data and reports error, including synchronous exceptions", async () => {
  const current = key();
  const results = [];
  startApprovalResource(() => { throw new Error("denied"); }, current, r => results.push(r));
  await settle();
  assert.deepEqual(results, [{ key: current, data: null, error: "denied" }]);
});
