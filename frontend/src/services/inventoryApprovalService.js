const BASE = '/api/crm/approvals/inventory/';
export const movementDirections = {RESTOCK:['ADD'], DAMAGE:['REMOVE'], COUNT_CORRECTION:['SET'], ADJUSTMENT:['ADD','REMOVE']};
export async function readInventoryPolicy(request) {
  const data = await request(`${BASE}capabilities/`);
  if (typeof data?.enabled !== 'boolean' || !(data.stage === null || ['MAKER','REVIEWER','APPROVER'].includes(data.stage)) || (!data.enabled && data.stage !== null)) throw new Error('Inventory approval policy could not be verified.');
  return data;
}
function pageResponse(data) {
  if (!Array.isArray(data?.results) || !Number.isSafeInteger(data.count) || data.count < 0) throw new Error('Invalid inventory response.');
  return data;
}
export async function listInventoryTargets(request, search='', page=1) {
  const query = new URLSearchParams({search, page:String(page)});
  const data = pageResponse(await request(`${BASE}products/?${query}`));
  if (!data.results.every(p => Number.isSafeInteger(p.id) && p.id > 0 && Number.isSafeInteger(p.stock) && p.stock >= 0 && typeof p.name === 'string' && typeof p.sku === 'string' && typeof p.updated_at === 'string' && Number.isFinite(Date.parse(p.updated_at)))) throw new Error('Invalid inventory product version.');
  return data;
}
export async function listInventoryApprovals(request, page=1) { return pageResponse(await request(`${BASE}?page=${page}`)); }
export function stockProposal(target, form) {
  if (!target || !Number.isSafeInteger(target.id) || target.id <= 0 || !Number.isSafeInteger(target.stock) || target.stock < 0 || !Number.isFinite(Date.parse(target.updated_at))) throw new Error('Choose a current inventory product.');
  if (!Object.hasOwn(movementDirections,form.movementType) || !movementDirections[form.movementType].includes(form.direction)) throw new Error('Movement type and direction do not match.');
  if (!/^\d+$/.test(String(form.quantity))) throw new Error('Enter a whole-number quantity.');
  const quantity=Number(form.quantity);
  if (!Number.isSafeInteger(quantity) || quantity > 1000000 || (form.direction !== 'SET' && quantity===0)) throw new Error('Invalid quantity.');
  const after = form.direction === 'ADD' ? target.stock+quantity : form.direction === 'REMOVE' ? target.stock-quantity : quantity;
  const delta=after-target.stock;
  if (after < 0 || after > 1000000 || !delta || Math.abs(delta)>10000) throw new Error('Stock must be 0–1,000,000; change must be 1–10,000 units.');
  return {payload:{product_id:target.id,expected_updated_at:target.updated_at,expected_stock:target.stock,direction:form.direction,quantity,movement_type:form.movementType},after,delta};
}
export function submitInventoryProposal(request,payload,reason,otp,key) {
  return request(BASE,{method:'POST',body:{action:'ADJUST_STOCK',payload,reason:reason.trim()},actionOtp:otp,idempotencyKey:key});
}
export function inventoryDecisions(stage,status) {
  return stage==='REVIEWER' && status==='PENDING_REVIEW' ? ['verify','reject'] : stage==='APPROVER' && status==='PENDING_APPROVAL' ? ['approve','reject'] : [];
}
export function decideInventoryProposal(request,row,stage,decision,note,otp,key) {
  if (!inventoryDecisions(stage,row.status).includes(decision) || !Number.isSafeInteger(row.id) || row.id<=0) throw new Error('Decision not allowed for this stage.');
  return request(`${BASE}${row.id}/decision/`,{method:'POST',body:{decision,note:note.trim()},actionOtp:otp,idempotencyKey:key});
}
