import assert from "node:assert/strict";
import test from "node:test";
import { PAGE_PERMISSION_REGISTRY } from "../auth/roles.js";
import {
  canAccessPage,
  defaultPermissionsForRole,
  getPermittedCrmPath,
} from "./staffUserService.js";
import { loadOptionalNotifications } from "./optionalNotifications.js";

const employee = (overrides = {}) => ({
  isAuthenticated: true,
  active: true,
  role: "SALES",
  organizationId: 1,
  permissions: [],
  ...overrides,
});

test("page access depends on explicit permissions, not role", () => {
  assert.equal(
    canAccessPage(employee({ permissions: ["leads"] }), "leads"),
    true
  );
  assert.equal(
    canAccessPage(employee({ permissions: ["leads"] }), "orders"),
    false
  );
  assert.equal(
    canAccessPage(employee({ permissions: ["orders"] }), "orders"),
    true
  );
  assert.equal(canAccessPage(employee(), "orders"), false);
  assert.equal(
    canAccessPage(employee({ role: "ADMIN" }), "orders"),
    false
  );
});

test("page access requires an authenticated active organization employee", () => {
  assert.equal(
    canAccessPage(employee({ isAuthenticated: false, permissions: ["leads"] }), "leads"),
    false
  );
  assert.equal(
    canAccessPage(employee({ active: false, permissions: ["leads"] }), "leads"),
    false
  );
  assert.equal(
    canAccessPage(employee({ organizationId: null, permissions: ["leads"] }), "leads"),
    false
  );
  assert.equal(
    canAccessPage(employee({ role: "CUSTOMER", permissions: ["leads"] }), "leads"),
    false
  );
});

test("role changes never generate page permissions and registry entries are complete", () => {
  assert.deepEqual(defaultPermissionsForRole("SALES"), []);
  assert.equal(canAccessPage(employee({ permissions: ["leads"] }), "notifications"), false);
  for (const [key, page] of Object.entries(PAGE_PERMISSION_REGISTRY)) {
    assert.ok(page.route, `${key} should define its route`);
    assert.ok(page.apiModule, `${key} should define its backend API module`);
    assert.ok(page.label, `${key} should define its permission label`);
  }
});

test("notification API failures stay local and do not reject page loading", async () => {
  const result = await loadOptionalNotifications(async () => {
    const error = new Error("Forbidden");
    error.status = 403;
    throw error;
  });

  assert.deepEqual(result, { rows: [], error: "Forbidden" });
});


test("organization administrators cannot inherit business pages from old grants", () => {
  const admin = employee({ role: "ADMIN", permissions: ["userManagement", "orders", "products", "auditLogs"] });
  assert.equal(canAccessPage(admin, "userManagement"), true);
  for (const key of ["orders", "products", "auditLogs"]) assert.equal(canAccessPage(admin, key), false);
  assert.equal(canAccessPage(employee({ permissions: ["userManagement"] }), "userManagement"), false);
  assert.equal(canAccessPage(employee({ role: "PLATFORM_ADMIN", permissions: ["orders"] }), "orders"), false);
});

test("finance has no automatic page access", () => {
  assert.deepEqual(defaultPermissionsForRole("FINANCE"), []);
  assert.equal(canAccessPage(employee({ role: "FINANCE" }), "orders"), false);
  assert.equal(canAccessPage(employee({ role: "FINANCE", permissions: ["orders"] }), "orders"), true);
  assert.equal(canAccessPage(employee({ role: "FINANCE", permissions: ["userManagement"] }), "userManagement"), false);
});


test("security approver with no page grants lands on recovery only", () => {
  const officer = employee({ role: "MANAGEMENT", recoveryAuthority: "APPROVER" });
  assert.equal(canAccessPage(officer, "accountRecovery"), true);
  assert.equal(getPermittedCrmPath(officer), "/crm/account-recovery");
  assert.equal(getPermittedCrmPath(officer, "/crm"), "/crm/account-recovery");
  assert.equal(getPermittedCrmPath(officer, "/crm/account-recovery?tab=pending"), "/crm/account-recovery?tab=pending");
  for (const page of ["dashboard", "orders", "products", "userManagement"]) {
    assert.equal(canAccessPage(officer, page), false);
  }
});

test("recovery access cannot be granted by normal page permissions", () => {
  for (const user of [
    employee({ role: "MANAGEMENT", permissions: ["accountRecovery"] }),
    employee({ role: "SALES", recoveryAuthority: "APPROVER" }),
    employee({ role: "CUSTOMER", recoveryAuthority: "APPROVER" }),
    employee({ role: "PLATFORM_ADMIN", recoveryAuthority: "APPROVER" }),
    employee({ role: "MANAGEMENT", recoveryAuthority: "APPROVER", active: false }),
    employee({ role: "MANAGEMENT", recoveryAuthority: "APPROVER", isAuthenticated: false }),
    employee({ role: "MANAGEMENT", recoveryAuthority: "APPROVER", organizationId: null }),
    employee({ role: "ADMIN", recoveryAuthority: "REVIEWER" }),
  ]) {
    assert.equal(canAccessPage(user, "accountRecovery"), false);
    assert.equal(getPermittedCrmPath(user, "/crm/account-recovery"), "/unauthorized");
  }
});

test("admin retains normal landing and can explicitly open recovery review", () => {
  const admin = employee({ role: "ADMIN", permissions: ["userManagement"], recoveryAuthority: "REVIEWER" });
  assert.equal(getPermittedCrmPath(admin), "/crm/users");
  assert.equal(getPermittedCrmPath(admin, "/crm/account-recovery"), "/crm/account-recovery");
  assert.equal(canAccessPage(admin, "orders"), false);
});

test("temporary administration is separate, time-limited and never grants user management", () => {
  const delegate = employee({role:"MANAGEMENT",temporaryAdminExpiresAt:new Date(Date.now()+60000).toISOString()});
  assert.equal(canAccessPage(delegate,"temporaryAdmin"),true);
  assert.equal(getPermittedCrmPath(delegate),"/crm/temporary-admin");
  assert.equal(getPermittedCrmPath(delegate,"/crm/temporary-admin?x=1"),"/crm/temporary-admin?x=1");
  assert.equal(canAccessPage(delegate,"userManagement"),false);
  assert.equal(canAccessPage(delegate,"accountRecovery"),false);
  for (const user of [{...delegate,role:"SALES"},{...delegate,temporaryAdminExpiresAt:new Date(Date.now()-1000).toISOString()},{...delegate,active:false}]) {
    assert.equal(canAccessPage(user,"temporaryAdmin"),false);
  }
});
