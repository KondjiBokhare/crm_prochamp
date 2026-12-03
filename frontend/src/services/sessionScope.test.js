import test from 'node:test';
import { Buffer } from 'node:buffer';
import assert from 'node:assert/strict';
import { sameSession, createScopedRefresh } from './sessionScope.js';
const token = (sub,sid,version) => `x.${Buffer.from(JSON.stringify({sub,sid,version})).toString('base64url')}.x`;
const pair = (sub,sid,v) => ({access:token(sub,sid,`a${v}`),refresh:token(sub,sid,`r${v}`)});
function deferred() { let resolve; const promise = new Promise(r=>{resolve=r;}); return {resolve,promise}; }

test('session identity compares both subject and session, not token version',()=>{
  assert.equal(sameSession(pair('1','a',1).access,pair('1','a',2).refresh),true);
  assert.equal(sameSession(pair('1','a',1).access,pair('2','a',1).access),false);
  assert.equal(sameSession(pair('1','a',1).access,pair('1','b',1).access),false);
  assert.equal(sameSession('bad','bad'),false);
});
test('concurrent refresh deduplicates exact token and commits before waiters continue',async()=>{
  let state=pair('1','a',1), calls=0;const next=pair('1','a',2), wait=deferred();
  const refresh=createScopedRefresh({read:()=>state,write:p=>{state=p;},rotate:()=>{calls++;return wait.promise;}});
  const first=refresh(state.refresh), second=refresh(state.refresh);assert.equal(first,second);
  await Promise.resolve();assert.equal(calls,1);wait.resolve(next);assert.deepEqual(await first,next);assert.deepEqual(state,next);
});
test('late refresh from old account cannot overwrite a new login or share its promise',async()=>{
  let state=pair('1','a',1);const old=deferred(), newLogin=pair('2','b',1), next=pair('2','b',2);
  const refresh=createScopedRefresh({read:()=>state,write:p=>{state=p;},rotate:r=>sameSession(r,newLogin.refresh)?Promise.resolve(next):old.promise});
  const stale=refresh(state.refresh);await Promise.resolve();state=newLogin;
  const fresh=refresh(newLogin.refresh);assert.notEqual(stale,fresh);await fresh;
  const rejection=assert.rejects(stale,/Session changed/);old.resolve(pair('1','a',2));await rejection;assert.deepEqual(state,next);
});
test('logout while refreshing prevents session resurrection',async()=>{
  let state=pair('1','a',1);const wait=deferred();const refresh=createScopedRefresh({read:()=>state,write:p=>{state=p;},rotate:()=>wait.promise});
  const pending=refresh(state.refresh);await Promise.resolve();state={access:null,refresh:null};
  const rejection=assert.rejects(pending,/Session changed/);wait.resolve(pair('1','a',2));await rejection;assert.equal(state.refresh,null);
});
test('wrong session refresh response is rejected without writing credentials',async()=>{
  const original=pair('1','a',1);const refresh=createScopedRefresh({read:()=>original,write:()=>assert.fail('unexpected write'),rotate:()=>pair('2','b',2)});
  await assert.rejects(refresh(original.refresh),/Session changed/);
});
