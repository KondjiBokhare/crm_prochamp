import test from "node:test";
import assert from "node:assert/strict";
import { customerAccountScope } from "./customerAccountScope.js";

const customer = { id: 7, email: "customer@example.test", role: "CUSTOMER", authProvider: "django" };

test("account forms remount on logout, account or role changes and provider changes", () => {
  const original = customerAccountScope(customer);
  for (const user of [null, { ...customer, id: 8 }, { ...customer, email: "other@example.test" }, { ...customer, role: "SUPPORT" }, { ...customer, authProvider: "demo" }]) {
    assert.notEqual(customerAccountScope(user), original);
  }
});

test("same account retains form state across ordinary profile updates", () => {
  assert.equal(customerAccountScope(customer), customerAccountScope({ ...customer, name: "Updated", active: true }));
  assert.equal(customerAccountScope(null), customerAccountScope(undefined));
});
