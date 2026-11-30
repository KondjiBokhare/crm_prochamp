export const APPROVAL_STAGES = ["MAKER", "REVIEWER", "APPROVER"];
export const APPROVAL_MODULE_ROLES = {
  categories: ["OPERATIONS"], products: ["OPERATIONS"], inventory: ["OPERATIONS"],
  support: ["SUPPORT"], orders: ["SUPPORT", "OPERATIONS"], returns: ["SUPPORT", "OPERATIONS"],
  shipments: ["OPERATIONS"], customers: ["SUPPORT", "SALES"], leads: ["SALES"],
  coupons: ["MARKETING"], campaigns: ["MARKETING"], banners: ["MARKETING"],
  homepagePromotions: ["MARKETING"], communications: ["MARKETING", "SALES"], segments: ["MARKETING", "SALES"],
};
