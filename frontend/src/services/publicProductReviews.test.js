import test from "node:test";
import assert from "node:assert/strict";
import { publicProductReviewData } from "./publicProductReviews.js";

test("public product reviews exclude explicit non-public statuses and malformed entries", () => {
  const result = publicProductReviewData({ items: [
    { id: 1, status: "APPROVED" }, { id: 2, moderation_status: "published" },
    { id: 3 }, { id: 4, moderationStatus: "PENDING" }, { id: 5, status: "REJECTED" },
    { id: 6, status: "HIDDEN" }, null, "invalid", { id: 7, status: "PUBLIC" },
  ], summary: { rating: "4.5", count: 99 } });
  assert.deepEqual(result.items.map(row => row.id), [1, 2, 3, 7]);
  assert.deepEqual(result.summary, { rating: 4.5, count: 4 });
});

test("missing or malformed review lists never generate demo reviews", () => {
  for (const value of [undefined, null, { items: {} }]) {
    assert.deepEqual(publicProductReviewData(value), { items: [], summary: { rating: 0, count: 0 } });
  }
});
