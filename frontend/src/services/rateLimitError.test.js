import test from "node:test";
import assert from "node:assert/strict";
import { retryAfterSeconds, rateLimitError, isTransientSessionError } from "./rateLimitError.js";

const response = (status, value) => ({ status, headers: new Headers(value === null ? {} : { "Retry-After": value }) });

test("parses delta seconds", () => { assert.equal(retryAfterSeconds("2700"),2700); assert.equal(retryAfterSeconds("0"),0); });
test("parses HTTP date relative to supplied clock", () => {
  assert.equal(retryAfterSeconds("Wed, 02 Dec 2026 06:01:00 GMT", Date.parse("2026-12-02T06:00:00Z")),60);
  assert.equal(retryAfterSeconds("Wed, 02 Dec 2026 06:01:00 GMT", Date.parse("2026-12-02T06:02:00Z")),0);
});
test("ignores absent, negative, invalid or unsafe duration", () => {
  for(const value of [null,"","-1","1.5","xyz","9999999999999999999999"]) assert.equal(retryAfterSeconds(value),null);
});
test("429 preserves original message and payload with rounded wait", () => {
  const err=Object.assign(new Error("Hourly record quota reached."),{status:429,payload:{detail:"quota"}});
  assert.equal(rateLimitError(err,response(429,"2701")),err);
  assert.equal(err.retryAfterSeconds,2701);assert.match(err.message,/46 minutes/);assert.equal(err.payload.detail,"quota");
});
test("missing Retry-After never invents duration", () => {
  const err=rateLimitError(new Error("Too many requests."),response(429,null));assert.equal(err.retryAfterSeconds,null);assert.match(err.message,/try again later/);
});
test("non-429 errors unchanged", () => {
  const err=new Error("Forbidden");assert.equal(rateLimitError(err,response(403,"60")),err);assert.equal(err.message,"Forbidden");assert.equal(err.retryAfterSeconds,undefined);
});
test("transient refresh errors must not trigger logout", () => {
  for(const status of [0,429,500,503,599]) assert.equal(isTransientSessionError({status}),true);
  for(const status of [400,401,403,404]) assert.equal(isTransientSessionError({status}),false);
});
