import { PAGE_PERMISSION_REGISTRY, normalizeRoleName } from './roles.js';
import { eligibleApprovalModule, APPROVAL_STAGES } from './approvalAuthorities.js';

// Suggestions only: neither role selection nor these helpers grants access.
const RECOMMENDED = {
  OPERATIONS: ['products', 'categories', 'inventory', 'orders', 'shipments', 'returns'],
  SALES: ['customers', 'customerDetails', 'leads', 'orders', 'interactions'],
  SUPPORT: ['support', 'customers', 'customerDetails', 'orders', 'returns', 'orderActivity', 'productReviews'],
  MARKETING: ['campaigns', 'coupons', 'banners', 'homepagePromotions', 'communications', 'segments'],
  FINANCE: ['orders', 'returns', 'analytics'],
  MANAGEMENT: ['dashboard', 'analytics'],
  ANALYST: ['analytics', 'abandonedCarts'],
};
const RESTRICTED = new Set(['userManagement', 'storefrontSettings', 'auditLogs']);
// These are implemented operations, NOT a claim of full module coverage.
const LIVE_APPROVALS = {
  categories: 'Creation and status changes',
  products: 'Creation, bulk, details, status and pricing; stock uses Inventory',
  inventory: 'Manual stock adjustments',
  coupons: 'Creation, terms and status',
  orders: 'Confirmed storefront order fulfillment',
  shipments: 'Whole-order packing and courier handover',
  returns: 'Customer return eligibility and pickup authorization',
  support: 'Ticket assignment, priority, resolution and status',
  productReviews: 'Verified review publication and policy moderation',
  leads: 'Lead creation, details, qualification, assignment, follow-ups and conversion',
  segments: 'Rule-based segment creation; existing segment edits are unavailable',
  campaigns: 'Draft creation, editing, scheduling, unscheduling and cancellation (no dispatch)',
  banners: 'Draft creation, editing, activation, pause and deletion',
  homepagePromotions: 'Featured selection and display settings',
  communications: 'Maker templates and independent communication publication approvals',
  storefrontSettings: 'Independent publication of logo, branding, homepage and footer settings',
};
export function recommendedPages(role) {
  const normalized = normalizeRoleName(role);
  return (Object.hasOwn(RECOMMENDED, normalized) ? RECOMMENDED[normalized] : []).filter(key =>
    Object.hasOwn(PAGE_PERMISSION_REGISTRY, key) && !RESTRICTED.has(key));
}
export function approvalCoverage(module) {
  return Object.hasOwn(LIVE_APPROVALS, module) ? LIVE_APPROVALS[module] : null;
}
export function eligibleLiveApprovalModules(role) {
  return Object.keys(LIVE_APPROVALS).filter(key => eligibleApprovalModule(normalizeRoleName(role), key));
}
export function replaceSuggestedPages(form) {
  const permissions = recommendedPages(form.role);
  return { ...form, permissions, approvalAuthorities: Object.fromEntries(
    Object.entries(form.approvalAuthorities || {}).filter(([key, stage]) =>
      permissions.includes(key) && eligibleApprovalModule(normalizeRoleName(form.role), key) && APPROVAL_STAGES.includes(stage))
  ) };
}
// Explicitly replaces the draft scope, never persists it. Only existing staff can
// receive a stage in the current API contract; invitations still assign pages only.
export function singleModuleDraft(form, module, stage, editing) {
  if (!eligibleLiveApprovalModules(form.role).includes(module) || (!editing && module === "storefrontSettings")) return form;
  if (editing && !APPROVAL_STAGES.includes(stage)) return form;
  return { ...form, permissions: [module], approvalAuthorities: editing ? { [module]: stage } : {} };
}
