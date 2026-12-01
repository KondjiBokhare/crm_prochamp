const BASE = "/api/crm/approvals/categories/";
const STAGES = ["MAKER", "REVIEWER", "APPROVER"];

export async function readCategoryApprovalPolicy(request) {
  const data = await request(`${BASE}capabilities/`);
  if (typeof data?.enabled !== "boolean" || !(data.stage === null || STAGES.includes(data.stage)) || (!data.enabled && data.stage !== null)) {
    throw new Error("Category approval policy could not be verified.");
  }
  return data;
}

export async function listCategoryApprovals(request, page = 1) {
  const data = await request(`${BASE}?page=${page}`);
  if (!Array.isArray(data?.results)) throw new Error("Invalid approval queue response.");
  return data;
}

export function submitCategoryApproval(request, {name, iconKey, reason, otp, idempotencyKey}) {
  return request(BASE, {method: "POST", body: {payload: {name: name.trim(), iconKey, active: true}, reason: reason.trim()}, actionOtp: otp, ...(idempotencyKey ? {idempotencyKey} : {})});
}

export function submitCategoryStatusApproval(request, {category, reason, otp, idempotencyKey}) {
  if (!category || typeof category.active !== "boolean" || !Number.isSafeInteger(Number(category.id)) || Number(category.id) <= 0) throw new Error("Select a valid category.");
  return request(BASE, {method: "POST", body: {action: "SET_STATUS", payload: {category_id: Number(category.id), expected_active: category.active, active: !category.active}, reason: reason.trim()}, actionOtp: otp, ...(idempotencyKey ? {idempotencyKey} : {})});
}

export function allowedCategoryDecisions(stage, status) {
  if (stage === "REVIEWER" && status === "PENDING_REVIEW") return ["verify", "reject"];
  if (stage === "APPROVER" && status === "PENDING_APPROVAL") return ["approve", "reject"];
  return [];
}

export function decideCategoryApproval(request, row, stage, decision, note, otp, idempotencyKey) {
  if (!allowedCategoryDecisions(stage, row.status).includes(decision)) throw new Error("Decision is not available for this stage.");
  return request(`${BASE}${encodeURIComponent(row.id)}/decision/`, {method: "POST", body: {decision, note: note.trim()}, actionOtp: otp, ...(idempotencyKey ? {idempotencyKey} : {})});
}
