// The public endpoint may omit moderation status. Explicit non-public states are excluded.
export function publicProductReviewData(result) {
  const items = (Array.isArray(result?.items) ? result.items : []).filter(review => {
    if (!review || typeof review !== "object") return false;
    const status = String(review.status || review.moderationStatus || review.moderation_status || "").trim().toUpperCase();
    return !status || ["APPROVED", "PUBLISHED", "PUBLIC"].includes(status);
  });
  return { items, summary: { rating: Number(result?.summary?.rating) || 0, count: items.length } };
}
