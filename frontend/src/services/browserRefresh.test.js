import test from 'node:test';
import assert from 'node:assert/strict';
import { cookieRequestBody, isCookieEndpoint, normaliseCookieSession, withBrowserAuthLock } from './browserRefresh.js';
import { createScopedRefresh, sameSession } from './sessionScope.js';

const scope = JSON.stringify(['12', 'session-a']);
const marker = `scope:${scope}`;
const access = version => `x.${btoa(JSON.stringify({sub:'12', sid:'session-a', version}))}.x`;

test('cookie transport accepts only scope hints in refresh and logout requests', () => {
  for (const path of ['/api/auth/refresh/', '/api/auth/logout/']) {
    assert.deepEqual(cookieRequestBody(path, {refresh: marker}), {session_scope: scope});
    assert.throws(() => cookieRequestBody(path, {refresh: access(1)}), /missing/);
    assert.throws(() => cookieRequestBody(path, {refresh: 'scope:invalid'}), /missing/);
  }
  assert.deepEqual(cookieRequestBody('/api/auth/login/', {email:'test@example.com'}), {email:'test@example.com'});
  assert.equal(isCookieEndpoint('/api/crm/orders/'), false);
});

test('cookie mode rejects legacy token pairs and mismatched session hints', () => {
  assert.throws(() => normaliseCookieSession({access:access(1), refresh:'raw', session_scope:scope}), /Unexpected/);
  assert.throws(() => normaliseCookieSession({access:access(1), session_scope:'wrong'}), /Unexpected/);
  assert.throws(() => normaliseCookieSession({access:marker, session_scope:scope}), /Unexpected/);
  const result = normaliseCookieSession({access:access(1), session_scope:scope});
  assert.equal(result.refresh, marker);
  assert.equal(sameSession(result.access, marker), true);
});

test('MFA challenges pass through without generating credentials', () => {
  const challenge = {mfa_required:true, challenge:'challenge'};
  assert.deepEqual(normaliseCookieSession(challenge), challenge);
  assert.throws(() => normaliseCookieSession({...challenge, refresh:'raw'}), /Unexpected/);
});

test('cookie scope marker works with rotation guard without storing refresh JWTs', async () => {
  let state = {access:access(1), refresh:marker};
  let calls = 0;
  const refresh = createScopedRefresh({read:()=>state,write:p=>{state=p;},rotate:async()=>{calls++;return normaliseCookieSession({access:access(2),session_scope:scope});}});
  const one = refresh(marker), two = refresh(marker);
  assert.equal(one,two);
  await one;
  assert.equal(calls,1);
  assert.equal(state.refresh,marker);
  assert.equal(state.access,access(2));
});

test('browser authentication operations require exclusive lock and fail closed without it', async () => {
  await assert.rejects(withBrowserAuthLock(()=>assert.fail('must not run'),null), /Web Locks/);
  const locks = {request(name, options, work) {
    assert.equal(name,'techgear-browser-auth-v1');
    assert.deepEqual(options,{mode:'exclusive'});
    return work();
  }};
  assert.equal(await withBrowserAuthLock(async()=>42,locks),42);
});

test('scope hints from different sessions cannot overwrite each other', async () => {
  const original = {access:access(1),refresh:marker};
  let state = original, finish;
  const refresh = createScopedRefresh({read:()=>state,write:()=>assert.fail('unexpected credential write'),rotate:()=>new Promise(r=>{finish=r;})});
  const pending = refresh(marker);
  await Promise.resolve();
  state = {access:null,refresh:'scope:["12","session-b"]'};
  const rejected = assert.rejects(pending,/Session changed/);
  finish(normaliseCookieSession({access:access(2),session_scope:scope}));
  await rejected;
});
