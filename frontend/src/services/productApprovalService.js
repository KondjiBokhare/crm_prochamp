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
export function submitProductApproval(request, payload, reason, otp, idempotencyKey, action="CREATE") {
  if (!Object.hasOwn(productActions,action)) throw new Error("Unsupported product operation.");
  return request(BASE, {method: "POST", body: {...(action==="CREATE"?{}:{action}), payload, reason: reason.trim()}, actionOtp: otp, idempotencyKey});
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

export const productActions = {CREATE: "Create product", BULK_CREATE: "Bulk create products (CSV)", UPDATE_DETAILS: "Edit product details", SET_STATUS: "Change product status", SET_PRICE: "Change price / MRP"};
export async function readProductChangeTarget(request, id) {
  const pk = Number(id);
  if (!Number.isSafeInteger(pk) || pk <= 0) throw new Error("Select a valid product.");
  const data = await request(`/api/crm/products/${pk}/`);
  if (Number(data?.id) !== pk || typeof data.updatedAt !== "string" || !Number.isFinite(Date.parse(data.updatedAt))) throw new Error("Product version could not be verified.");
  return data;
}
export function productDetailsForm(product, categories) {
  const join = value => Array.isArray(value) ? value.join("\n") : "";
  return {price: String(product.price ?? ""), mrp: String(product.mrp ?? ""), name:product.name || "", brand:product.brand || "", category_id:String(categories.find(c=>c.name===product.category)?.id || ""), subcategory:product.subcategory || "", short_description:product.shortDescription || "", specs:product.specs || "", images:join(product.images), highlights:join(product.highlights), tags:join(product.tags), status:product.status};
}
export function productChangeProposal(action, product, original, form) {
  const target = {product_id:Number(product.id), expected_updated_at:product.updatedAt};
  if (action === "SET_STATUS") {
    if (!["Draft","Active","Inactive"].includes(form.status) || form.status === product.status) throw new Error("Select a different product status.");
    return {...target, status:form.status};
  }
  if (action === "SET_PRICE") {
    const money = (value, nullable=false) => {
      const raw = String(value ?? "").trim();
      if (nullable && !raw) return null;
      if (!/^\d{1,10}(?:\.\d{1,2})?$/.test(raw)) throw new Error("Enter a positive amount with up to 10 whole digits and 2 decimal places.");
      const [whole, fraction=""] = raw.split(".");
      const cents = Number(whole)*100 + Number(fraction.padEnd(2,"0"));
      if (cents <= 0) throw new Error("Price and MRP must be positive.");
      return {cents, value:`${Math.floor(cents/100)}.${String(cents%100).padStart(2,"0")}`};
    };
    const price = money(form.price), mrp = money(form.mrp,true);
    if (mrp && mrp.cents < price.cents) throw new Error("MRP cannot be lower than selling price.");
    const samePrice=Number(product.price)===price.cents/100;
    const sameMrp=mrp ? product.mrp != null && Number(product.mrp)===mrp.cents/100 : product.mrp == null;
    if(samePrice && sameMrp) throw new Error("Change at least one price.");
    return {...target, price:price.value, mrp:mrp?.value ?? null};
  }
  if (action !== "UPDATE_DETAILS") throw new Error("Unsupported product operation.");
  const changes = {};
  for (const field of ["name","brand","subcategory","short_description","specs"]) if(form[field]!==original[field]) changes[field]=form[field].trim();
  if(form.category_id!==original.category_id) {
    const id=Number(form.category_id);
    if(!Number.isSafeInteger(id)||id<=0) throw new Error("Select a valid category.");
    changes.category_id=id;
  }
  for(const field of ["images","highlights","tags"]) if(form[field]!==original[field]) {
    const values=lines(form[field]);
    if(values.length>(field==="images"?5:20)) throw new Error(`Too many ${field}.`);
    if(field==="images" && values.some(v=>{try{const u=new URL(v);return !["http:","https:"].includes(u.protocol)||!!u.username||!!u.password;}catch{return true;}})) throw new Error("Use HTTP(S) image URLs without credentials.");
    changes[field]=values;
  }
  if (!Object.keys(changes).length) throw new Error("Change at least one product detail.");
  return {...target, changes};
}
