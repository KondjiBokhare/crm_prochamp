export async function loadOptionalNotifications(load) {
  try {
    const rows = await load();
    return {
      rows: Array.isArray(rows) ? rows : [],
      error: "",
    };
  } catch (error) {
    return {
      rows: [],
      error: error?.message || "CRM notifications are temporarily unavailable.",
    };
  }
}


export function canUseStaffNotifications(user, isAuthenticated) {
  return Boolean(isAuthenticated && user?.active === true && user?.organizationId &&
    user?.isSuperAdmin !== true &&
    ["SALES", "MARKETING", "SUPPORT", "OPERATIONS", "MANAGEMENT", "ANALYST", "FINANCE"].includes(user?.role));
}
