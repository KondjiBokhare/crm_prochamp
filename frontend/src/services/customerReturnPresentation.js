const refundStates = {
  QUEUED: { title: 'Refund authorized', tone: 'pending', detail: 'Your refund is authorized and waiting for gateway submission.', step: 0 },
  CREATING: { title: 'Awaiting gateway confirmation', tone: 'pending', detail: 'Refund creation has not yet been confirmed by the payment gateway.', step: 1 },
  PENDING: { title: 'Refund processing', tone: 'pending', detail: 'The payment gateway is processing your refund.', step: 1 },
  PROCESSED: { title: 'Test refund processed', tone: 'success', detail: 'The payment gateway has confirmed this test refund.', step: 2 },
  REVIEW: { title: 'Support review required', tone: 'attention', detail: 'Your refund requires verification by support. Please contact customer support if needed.', step: 1 },
};
const returnStates = {
  REQUESTED: ['Request submitted', 'pending'], APPROVED: ['Pickup authorized', 'neutral'],
  REJECTED: ['Request declined', 'attention'], ITEM_RECEIVED: ['Item received', 'neutral'],
  INSPECTED: ['Inspection complete', 'neutral'], REFUND_PENDING: ['Refund pending', 'pending'],
  REPLACEMENT_PENDING: ['Replacement pending', 'pending'], CLOSED: ['Return closed', 'neutral'],
};
export function returnPresentation(status) {
  const [title, tone] = Object.hasOwn(returnStates, status) ? returnStates[status] : ['Status unavailable', 'neutral'];
  return { title, tone };
}
export function refundPresentation(state) {
  return Object.hasOwn(refundStates, state) ? refundStates[state] : { title: 'Refund status unavailable', tone: 'neutral', detail: 'Refresh to check the latest refund status.', step: -1 };
}
export function formatRefundAmount(paise) {
  if (!Number.isSafeInteger(paise) || paise <= 0) return 'Amount unavailable';
  return new Intl.NumberFormat('en-IN', { style: 'currency', currency: 'INR' }).format(paise / 100);
}
