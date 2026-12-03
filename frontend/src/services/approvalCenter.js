import { CROSS_DEPARTMENT_MODULES, ORDINARY_ROLES, APPROVAL_STAGES, eligibleApprovalModule } from '../auth/approvalAuthorities.js';
export const CENTER_PATH='/crm/approval-center';
export const STATUS_LABELS={PENDING_REVIEW:'Awaiting review',PENDING_APPROVAL:'Awaiting approval',APPLIED:'Applied',REJECTED:'Rejected',EXPIRED:'Expired'};
export const STATUS_COLORS={PENDING_REVIEW:'#d97706',PENDING_APPROVAL:'#2563eb',APPLIED:'#16a34a',REJECTED:'#dc2626',EXPIRED:'#94a3b8'};
export function canAccessApprovalCenter(user){
  if (!user?.isAuthenticated || user.active!==true || !user.organizationId || user.isSuperAdmin || user.isDemo || !Array.isArray(user.permissions)) return false;
  if(user.role==='ADMIN') return user.permissions.includes('userManagement');
  return ORDINARY_ROLES.includes(user.role) && Object.entries(user.approvalAuthorities||{}).some(([module,stage])=>CROSS_DEPARTMENT_MODULES.includes(module)&&eligibleApprovalModule(user.role,module)&&user.permissions.includes(module)&&APPROVAL_STAGES.includes(stage));
}
export async function fetchApprovalCenter(request,{module='',status='',page=1}={}){
  const params=new URLSearchParams({page:String(page)});
  if(module)params.set('module',module);if(status)params.set('status',status);
  const data=await request(`/api/crm/approvals/center/?${params}`);
  if(!Array.isArray(data?.results)||!Array.isArray(data.modules)||!Array.isArray(data.trend)||typeof data.overview!=='boolean'||!Number.isSafeInteger(data.count)||data.count<0||!Object.keys(STATUS_LABELS).every(k=>Number.isSafeInteger(data.counts?.[k])&&data.counts[k]>=0))throw new Error('Invalid approval dashboard response.');
  return data;
}
export function chartSlices(counts){
  const total=Object.keys(STATUS_LABELS).reduce((sum,k)=>sum+counts[k],0);let offset=0;
  return Object.keys(STATUS_LABELS).map(key=>{const fraction=total?counts[key]/total:0;const slice={key,count:counts[key],fraction,offset};offset+=fraction;return slice;});
}
