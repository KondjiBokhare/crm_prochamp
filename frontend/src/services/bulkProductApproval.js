import { productProposal } from './productApprovalService.js';

export const BULK_MAX_ROWS = 100;
export const BULK_MAX_BYTES = 256 * 1024;
const required = ['name','sku','brand','category_id','price'];
const optional = ['mrp','stock','status','subcategory','images','short_description','specs','highlights','tags'];

// Strict comma-separated CSV, including escaped quotes and quoted newlines.
function csvRows(text) {
  const records = []; let row = [], value = '', state = 'start';
  const field = () => { row.push(value); value = ''; state = 'start'; };
  const record = () => { field(); if (row.some(v => v.trim() !== '')) records.push(row); row = []; };
  for (let i = 0; i < text.length; i++) {
    const c = text[i];
    if (state === 'quoted') {
      if (c === '"') { if (text[i+1] === '"') { value += '"'; i++; } else state = 'closed'; }
      else value += c;
    } else if (c === ',') field();
    else if (c === '\n' || c === '\r') { if (c === '\r' && text[i+1] === '\n') i++; record(); }
    else if (state === 'closed') throw new Error('Unexpected character after closing CSV quote.');
    else if (c === '"') { if (state !== 'start') throw new Error('Unexpected quote in CSV field.'); state = 'quoted'; }
    else { value += c; state = 'plain'; }
  }
  if (state === 'quoted') throw new Error('Unclosed CSV quote.');
  if (row.length || value || state === 'closed') record();
  return records;
}

export function parseBulkProductCsv(text, categories) {
  if (typeof text !== 'string' || new TextEncoder().encode(text).length > BULK_MAX_BYTES) throw new Error('CSV must be at most 256 KiB.');
  const records = csvRows(text.replace(/^\uFEFF/, ''));
  if (records.length < 2 || records.length > BULK_MAX_ROWS + 1) throw new Error('CSV must contain 1–100 product rows.');
  const headers = records.shift().map(v => v.trim().toLowerCase());
  if (new Set(headers).size !== headers.length || !required.every(v => headers.includes(v)) || headers.some(v => ![...required,...optional].includes(v))) throw new Error('Invalid CSV columns. Use the provided template; no extra or duplicate columns.');
  const products = [], errors = [], seen = new Set();
  const lengths = {name:200,sku:64,brand:120,subcategory:120,short_description:4000,specs:8000};
  const money = v => /^\d{1,10}(?:\.\d{1,2})?$/.test(v) && Number(v) > 0;
  for (const [i, cells] of records.entries()) {
    try {
      if (cells.length !== headers.length) throw new Error('Column count does not match header.');
      const values = Object.fromEntries(headers.map((h,j) => [h,cells[j].trim()]));
      const f = {subcategory:'',mrp:'',stock:'0',status:'Draft',images:'',short_description:'',specs:'',highlights:'',tags:'',...values};
      f.stock ||= '0'; f.status ||= 'Draft';
      if (required.some(h => !f[h])) throw new Error('Required field is missing.');
      if (Object.entries(lengths).some(([h,n]) => f[h].length > n)) throw new Error('A text field exceeds its length limit.');
      if (!money(f.price) || (f.mrp && (!money(f.mrp) || Number(f.mrp) < Number(f.price)))) throw new Error('Invalid selling price or MRP.');
      if (!/^\d+$/.test(f.stock) || !/^\d+$/.test(f.category_id)) throw new Error('Stock and category ID must be integers.');
      const category = categories.find(c => c.id === Number(f.category_id));
      if (!category || !['Draft','Active','Inactive'].includes(f.status) || (f.status === 'Active' && !category.active)) throw new Error('Invalid category or product status.');
      const p = productProposal(f);
      if (p.images.some(v => v.length > 2048) || p.highlights.some(v => v.length > 300) || p.tags.some(v => v.length > 80)) throw new Error('Image URL, highlight or tag is too long.');
      const sku = p.sku.toLowerCase();
      if (seen.has(sku)) throw new Error('Duplicate SKU in batch.');
      seen.add(sku); products.push(p);
    } catch (e) { errors.push(`Product row ${i+1}: ${e.message}`); }
  }
  if (errors.length) throw new Error(errors.join('\n'));
  if (products.reduce((sum,p) => sum+p.stock,0) > 100000) throw new Error('Total opening stock exceeds 100,000 units.');
  if (new TextEncoder().encode(JSON.stringify({products})).length > BULK_MAX_BYTES) throw new Error('Normalized batch exceeds 256 KiB.');
  return products;
}

export function bulkValidationMessage(error) {
  const rows = error?.payload?.errors?.products;
  if (!rows || typeof rows !== 'object' || Array.isArray(rows)) return null;
  return Object.entries(rows).map(([row,fields]) => `Product row ${row}: ${Object.entries(fields).map(([field, messages]) => `${field}: ${Array.isArray(messages) ? messages.join(', ') : String(messages)}`).join('; ')}`).join('\n');
}
