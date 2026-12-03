import test from "node:test";
import assert from "node:assert/strict";
import { isApprovalExpired } from "./approvalExpiry.js";

const deadline = "2026-12-02T12:00:00Z";
const now = Date.parse(deadline);

test("approval remains available only before its deadline", () => {
  assert.equal(isApprovalExpired(deadline, now - 1), false);
  assert.equal(isApprovalExpired(deadline, now), true);
  assert.equal(isApprovalExpired(deadline, now + 1), true);
});

test("invalid approval deadline or clock fails closed", () => {
  for (const value of [undefined, null, "", "invalid", 0]) {
    assert.equal(isApprovalExpired(value, now), true);
  }
  for (const value of [undefined, null, NaN, Infinity]) {
    assert.equal(isApprovalExpired(deadline, value), true);
  }
});

test("timezone offsets represent the same instant", () => {
  assert.equal(isApprovalExpired("2026-12-02T17:30:00+05:30", now), true);
});

test("submit-time deadline guard reads the current clock and fails closed", async () => {
  const { hasApprovalDeadlinePassed } = await import("./approvalExpiry.js");
  assert.equal(hasApprovalDeadlinePassed("2000-01-01T00:00:00Z"), true);
  assert.equal(hasApprovalDeadlinePassed("2999-01-01T00:00:00Z"), false);
  assert.equal(hasApprovalDeadlinePassed(null), true);
});
