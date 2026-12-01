const BASE = "/api/crm/approvals/products/";
const STAGES = ["MAKER", "REVIEWER", "APPROVER"];
export async function readProductApprovalPolicy(request) {
  const data = await request(`${BASE}capabilities/`);
  if (typeof data?.enabled !== "boolean" || !(data.stage === null || STAGES.includes(data.stage)) || (!data.enabled && data.stage !== null)) throw new Error("Product approval policy could not be verified.");
  if (data.stage === "MAKER" && (!Array.isArray(data.categories) || !data.categories.every(c => Number.isSafeInteger(c.id) && c.id > 0 && typeof c.name === "string" && typeof c.active === "boolean"))) throw new Error("Product category choices could not be verified.");
  return data;
}
export async function listProductApprovals(request, page = 1) {
  const data = await request(`${BASE}?page=${page}`);
  if (!Array.isArray(data?.results)) throw new Error("Invalid product approval queue response.");
  return data;
}
const lines = value => String(value || "").split("\n").map(v => v.trim()).filter(Boolean);
export function productProposal(form) {
  const category_id = Number(form.category_id), stock = Number(form.stock);
  if (!Number.isSafeInteger(category_id) || category_id <= 0 || !Number.isSafeInteger(stock) || stock < 0 || stock > 100000) throw new Error("Select a valid category and opening stock (0–100000).");
  const images = lines(form.images), highlights = lines(form.highlights), tags = lines(form.tags);
  if (images.length > 5 || images.some(value => { try { const u = new URL(value); return !["http:", "https:"].includes(u.protocol) || !!u.username || !!u.password; } catch {return true;} })) throw new Error("Use up to five HTTP(S) image URLs without credentials.");
  if (highlights.length > 20 || tags.length > 20) throw new Error("Use at most 20 highlights and 20 tags.");
  return {name: form.name.trim(), sku: form.sku.trim(), brand: form.brand.trim(), category_id, subcategory: form.subcategory.trim(), price: form.price.trim(), mrp: form.mrp.trim() || null, stock, status: form.status, images, short_description: form.short_description.trim(), specs: form.specs.trim(), highlights, tags};
}
export function submitProductApproval(request, payload, reason, otp, idempotencyKey) {
  return request(BASE, {method: "POST", body: {payload, reason: reason.trim()}, actionOtp: otp, idempotencyKey});
}
export function allowedProductDecisions(stage, status) {
  if (stage === "REVIEWER" && status === "PENDING_REVIEW") return ["verify", "reject"];
  if (stage === "APPROVER" && status === "PENDING_APPROVAL") return ["approve", "reject"];
  return [];
}
export function decideProductApproval(request, row, stage, decision, note, otp, idempotencyKey) {
  if (!allowedProductDecisions(stage, row.status).includes(decision)) throw new Error("Decision is not available for this stage.");
  return request(`${BASE}${encodeURIComponent(row.id)}/decision/`, {method: "POST", body: {decision, note: note.trim()}, actionOtp: otp, idempotencyKey});
}
