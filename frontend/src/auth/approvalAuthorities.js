export const APPROVAL_STAGES = ["MAKER", "REVIEWER", "APPROVER"];
export const APPROVAL_MODULE_ROLES = {
  categories: ["OPERATIONS"], products: ["OPERATIONS"], inventory: ["OPERATIONS"],
  productReviews: ["SUPPORT"], support: ["SUPPORT"], orders: ["SUPPORT", "OPERATIONS"], returns: ["SUPPORT", "OPERATIONS"],
  shipments: ["OPERATIONS"], customers: ["SUPPORT", "SALES"], leads: ["SALES"],
  coupons: ["MARKETING"], campaigns: ["MARKETING"], banners: ["MARKETING"],
  homepagePromotions: ["MARKETING"], communications: ["MARKETING", "SALES"], segments: ["MARKETING", "SALES"], storefrontSettings: ["MARKETING"],
};

// Department remains a recommendation, not automatic authority. Only completed
// approval workspaces allow cross-department assignments.
export const ORDINARY_ROLES = Object.freeze(["SALES","SUPPORT","MARKETING","OPERATIONS","MANAGEMENT","ANALYST","FINANCE"]);
export const CROSS_DEPARTMENT_MODULES = Object.freeze(["categories","products","inventory","coupons","orders","shipments","returns","support","productReviews","campaigns","banners","homepagePromotions","segments","leads","storefrontSettings","communications"]);
export function eligibleApprovalModule(role, module) {
  return ORDINARY_ROLES.includes(role) && Object.hasOwn(APPROVAL_MODULE_ROLES,module) &&
    (APPROVAL_MODULE_ROLES[module].includes(role) || CROSS_DEPARTMENT_MODULES.includes(module));
}
export function isCrossDepartment(role,module) {
  return eligibleApprovalModule(role,module) && !APPROVAL_MODULE_ROLES[module].includes(role);
}
export function newCrossDepartmentAssignments(role, grants, previous = {}) {
  return Object.entries(grants || {}).filter(([module,stage]) => isCrossDepartment(role,module) && APPROVAL_STAGES.includes(stage) && previous[module] !== stage).sort(([a],[b])=>a.localeCompare(b));
}
export function departmentChangePayload(currentRole, newRole, reason) {
  if (!ORDINARY_ROLES.includes(currentRole) || !ORDINARY_ROLES.includes(newRole) || currentRole===newRole) throw new Error("Choose a different staff department.");
  const note=String(reason || "").trim();
  if (!note || note.length>500) throw new Error("Enter a department change reason (1–500 characters).");
  return {role:newRole,expected_role:currentRole,role_change_reason:note};
}
