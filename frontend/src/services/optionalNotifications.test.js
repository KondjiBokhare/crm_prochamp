import assert from "node:assert/strict";
import test from "node:test";
import { canUseStaffNotifications } from "./optionalNotifications.js";

const staff = { role: "SUPPORT", active: true, organizationId: 1 };
test("only active organization business staff may request CRM notifications", () => {
  assert.equal(canUseStaffNotifications(staff, true), true);
  assert.equal(canUseStaffNotifications({ ...staff, role: "FINANCE" }, true), true);
  for (const role of ["ADMIN", "PLATFORM_ADMIN", "CUSTOMER"]) {
    assert.equal(canUseStaffNotifications({ ...staff, role }, true), false);
  }
  assert.equal(canUseStaffNotifications({ ...staff, isSuperAdmin: true }, true), false);
  assert.equal(canUseStaffNotifications({ ...staff, active: false }, true), false);
  assert.equal(canUseStaffNotifications({ ...staff, organizationId: null }, true), false);
  assert.equal(canUseStaffNotifications(staff, false), false);
});
