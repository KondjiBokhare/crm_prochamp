import test from 'node:test';
import assert from 'node:assert/strict';
import { composeProblems, templateProblems, dispatchOptions, validOtp } from './communicationValidation.js';
const form={channel:'In-app',subject:"Today's update",body:'Your order is ready. धन्यवाद!',audience:'all',type:'general',link:'/orders',templateId:'',scheduledAt:''};
const template={name:'Order update',channel:'In-app',subject:form.subject,body:form.body,category:'Transactional',status:'Draft'};
test('valid multilingual messages and apostrophes are accepted; OTP only for dispatch',()=>{
 assert.deepEqual(templateProblems(template),[]);
 assert.deepEqual(composeProblems(form,'123456',true,false),[]);
 assert.ok(composeProblems(form,'',true,false).length);
 assert.deepEqual(composeProblems(form,'',false,false),[]);
});
test('text, length and markup validation rejects malformed values',()=>{
 for(const body of ['    ','<script>alert(1)</script>','hidden\u0000text','x'.repeat(2001),123]) assert.ok(composeProblems({...form,body},'123456',true,false).length);
 assert.ok(templateProblems({...template,name:'a'}).length);
 assert.ok(templateProblems({...template,category:'invalid'}).length);
});
test('audience, template identifiers and links are strict allowlists',()=>{
 for(const audience of ['typo','segment:0','segment:1 OR 1=1','segment:1e2']) assert.ok(composeProblems({...form,audience},'123456',true,false).length);
 for(const link of ['//example.com','javascript:alert(1)','https://example.com']) assert.ok(composeProblems({...form,link},'123456',true,false).length);
 assert.ok(composeProblems({...form,templateId:'1.5'},'123456',true,false).length);
});
test('future schedule required and serialized with timezone',()=>{
 assert.ok(composeProblems({...form,scheduledAt:'2020-01-01T00:00'},'123456',true,true).length);
 const scheduledAt='2099-01-01T12:00'; const result=dispatchOptions({...form,scheduledAt},'123456'); assert.equal(result.body.scheduledAt,new Date(scheduledAt).toISOString());
});
test('fresh OTP travels only in header option; server owns actor',()=>{
 const result=dispatchOptions({...form,actor:'spoofed'},'123456');
 assert.equal(result.actionOtp,'123456'); assert.equal(result.body.actor,undefined); assert.equal(result.body.otp,undefined);
 for(const bad of ['12345','1234567','१२३४५६','abc123']) assert.equal(validOtp(bad),false);
 assert.throws(()=>dispatchOptions(form,''));
});
