import test from 'node:test';
import assert from 'node:assert/strict';
import { bannerSubmissionBlocker, bannerNeedsPager, bannerPreviewColors } from './bannerWorkspacePresentation.js';
import { CREATE, EDIT } from './promotionApproval.js';
const form = { name:'Sale',title:'PC sale',placement:'HERO',target_url:'/products',image_url:'',background_color:'#123456',text_color:'#ffffff',start_date:'2026-12-03',end_date:'2026-12-10' };
const proposal = { proposed:true,action:CREATE,form,note:'Verified promotion details',otp:'123456',busy:false };
test('banner submission guidance uses existing payload validation',()=>{
  assert.equal(bannerSubmissionBlocker(proposal),'');
  assert.match(bannerSubmissionBlocker({...proposal,form:{...form,target_url:'https://external.example'}}),/same-site/);
  assert.match(bannerSubmissionBlocker({...proposal,action:EDIT,target:null}),/eligible banner/);
  assert.match(bannerSubmissionBlocker({...proposal,note:'short'}),/10 characters/);
});
test('banner decisions require an allowed decision and fresh six-digit input',()=>{
  const decision={proposed:false,allowed:['verify','reject'],decision:'verify',note:'Reviewed evidence',otp:'123456'};
  assert.equal(bannerSubmissionBlocker(decision),'');
  assert.match(bannerSubmissionBlocker({...decision,decision:'approve'}),/available decision/);
  assert.match(bannerSubmissionBlocker({...decision,otp:'abc123'}),/six-digit/);
  assert.match(bannerSubmissionBlocker({...decision,busy:true}),/progress/);
});
test('banner pager hides single pages while keeping navigation from later pages',()=>{
  assert.equal(bannerNeedsPager({next:null},1),false);
  assert.equal(bannerNeedsPager({next:'next-page'},1),true);
  assert.equal(bannerNeedsPager(null,2),true);
});
test('banner preview only accepts six-digit hex colors',()=>{
  assert.deepEqual(bannerPreviewColors(form),{backgroundColor:'#123456',color:'#ffffff'});
  assert.deepEqual(bannerPreviewColors({background_color:'url(https://example.com)',text_color:'red'}),{backgroundColor:'#26364d',color:'#ffffff'});
});
