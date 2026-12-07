"""One test-mode returned-item refund per captured payment; no stock mutation."""
from decimal import Decimal, InvalidOperation
from django.conf import settings
from .business_approvals import ApprovalConflict
from .models import (RazorpayRefund, RazorpayAttempt, SecureReplacement, OrderReturnRequest as Return,
    BusinessApprovalRequest as Approval, OrderActivityEvent, Notification)
from .services import create_audit_log
from .replacement_approvals import digest, disposition_evidence

ACTION = 'AUTHORIZE_RETURN_REFUND'


def enabled(org_id=None):
    from .order_fulfillment_approvals import refund_enabled
    from .return_disposition import enabled as disposition_enabled
    return bool(getattr(settings, 'RETURN_REFUND_APPROVAL_REQUIRED', False) and refund_enabled(org_id) and disposition_enabled())


def paise(value):
    try:
        if isinstance(value, bool):
            raise ValueError()
        n = Decimal(str(value)) * 100
        if not n.is_finite() or n != n.to_integral_value() or not 0 <= n <= 10**14:
            raise ValueError()
        return int(n)
    except (ValueError, InvalidOperation, TypeError):
        raise ApprovalConflict('Original pricing requires reconciliation.')


def calculate_amount(details, captured, product_id, qty):
    """Allocate net merchandise value pro-rata in integer paise; round down.

    Original selling prices already include MRP discount. Delivery is excluded.
    """
    try:
        items = details['items']
        if not isinstance(items, list) or not items or len({i['id'] for i in items}) != len(items):
            raise ValueError()
        if any(type(i['quantity']) is not int or i['quantity'] <= 0 or paise(i['price']) <= 0 or paise(i['mrp']) < paise(i['price']) for i in items):
            raise ValueError()
        gross = sum(paise(i['price'])*i['quantity'] for i in items)
        mrp = sum(paise(i['mrp'])*i['quantity'] for i in items)
        coupon, delivery = paise(details['couponDiscount']), paise(details['delivery'])
        net = gross - coupon
        if (net <= 0 or paise(details['subtotal']) != mrp or paise(details['discount']) != mrp-gross
                or paise(details['total']) != captured or net+delivery != captured):
            raise ValueError()
        item = next(i for i in items if i['id'] == product_id)
        if type(qty) is not int or not 1 <= qty <= item['quantity']:
            raise ValueError()
        amount = paise(item['price'])*qty*net//gross
        if not 100 <= amount <= min(captured, 10000000):
            raise ValueError()
        return {'refund_amount_paise':amount,'captured_amount_paise':captured,'merchandise_gross_paise':gross,
                'coupon_discount_paise':coupon,'delivery_excluded_paise':delivery,'returned_gross_paise':paise(item['price'])*qty}
    except (ValueError, KeyError, StopIteration, TypeError):
        raise ApprovalConflict('Refund amount or original pricing requires reconciliation.')


def snapshot(org_id, return_id, lock=False, existing=None):
    from .return_approvals import _snapshot, INSPECT
    if not enabled(org_id):
        raise ApprovalConflict('Returned product test refund is disabled.')
    ret, evidence = _snapshot(org_id, return_id, lock=lock, action=INSPECT, after_inspection=True, refund_record=existing)
    from .razorpay_demo_scope import order_allowed
    if not order_allowed(ret.order):
        raise ApprovalConflict('Order is outside the authorized demo scope.')
    item = ret.secure_item
    if item.preferred_resolution != 'REFUND' or SecureReplacement.objects.filter(item=item).exists():
        raise ApprovalConflict('An unresolved refund-only return is required.')
    attempt = RazorpayAttempt.objects.filter(allocation=item.allocation_line.allocation, state='PAID', key_id=settings.RAZORPAY_KEY_ID).first()
    if not attempt or ret.order.crm_data.get('paymentMethod') not in ('UPI','Credit / Debit Card'):
        raise ApprovalConflict('Only verified original Razorpay test payments are supported.')
    refunds = RazorpayRefund.objects.filter(attempt=attempt)
    if existing is not None:
        if existing.return_item_id != item.pk or existing.attempt_id != attempt.pk:
            raise ApprovalConflict('Refund linkage mismatch.')
        refunds = refunds.exclude(pk=existing.pk)
    if refunds.exists():
        raise ApprovalConflict('A refund already exists for this payment; manual review required.')
    disposition, inspection, proof, ip, counts = disposition_evidence(org_id,ret,evidence,lock=lock)
    evidence.update(disposition_id=disposition.pk,disposition_approval_id=proof.pk,inspection_id=inspection.pk,
        inspection_approval_id=ip.pk,**counts,payment_attempt_id=attempt.pk,pricing_fingerprint=digest(ret.order.crm_data),
        **calculate_amount(ret.order.crm_data,attempt.amount,item.allocation_line.product_id,item.quantity))
    if existing is not None:
        # Lifecycle changed only when the authorization queued the refund.
        evidence.update(status=Return.Status.INSPECTED,expected_updated_at=existing.approval.payload['expected_updated_at'])
    evidence.pop('fingerprint',None)
    evidence['fingerprint']=digest(evidence)
    return (ret, attempt), evidence


def queue(row, org, actor, validated):
    ret, attempt = validated
    record = RazorpayRefund.objects.create(attempt=attempt,approval=row,return_item=ret.secure_item,
        receipt=f'tg-return-refund-{row.pk}',amount=row.payload['refund_amount_paise'])
    ret.status=Return.Status.REFUND_PENDING
    ret.reviewed_by=actor
    ret.resolution_note=f'Test refund authorized; awaiting gateway verification (approval #{row.pk}).'
    ret.save(update_fields=['status','reviewed_by','resolution_note','updated_at'])
    create_audit_log(org,actor,'CREATE','RazorpayRefund',record.pk,'Returned item test refund authorized; not yet processed.')
    return record.pk


def local_evidence(record):
    p=record.approval
    if (p.module!='returns' or p.action!=ACTION or p.status!=Approval.Status.APPLIED or p.result_id!=record.pk
            or p.organization_id!=record.attempt.allocation.organization_id or not p.decided_at or not p.reviewer_id or not p.approver_id
            or len({p.maker_id,p.reviewer_id,p.approver_id})!=3):
        raise ApprovalConflict('Refund authorization mismatch.')
    (ret,attempt), evidence=snapshot(p.organization_id,p.payload['return_id'],lock=True,existing=record)
    if evidence!=p.payload or record.amount!=evidence['refund_amount_paise'] or attempt.pk!=record.attempt_id:
        raise ApprovalConflict('Returned product refund evidence changed.')
    return ret


def complete(record,org,ret):
    actor=record.approval.approver
    ret.status=Return.Status.CLOSED
    ret.resolution_note=f'Verified Razorpay test refund; record #{record.pk}.'
    ret.save(update_fields=['status','resolution_note','updated_at'])
    OrderActivityEvent.objects.create(organization=org,order=ret.order,event_type=OrderActivityEvent.EventType.RETURN,
        message='Returned item test refund verified.',metadata={'return_request_id':ret.pk,'refund_id':record.pk,'amount_paise':record.amount},created_by=actor)
    create_audit_log(org,actor,'UPDATE','RazorpayRefund',record.pk,'Returned item test refund verified; return closed.')
    if ret.requested_by.email:
        Notification.objects.create(organization=org,title='Return refund processed (test)',message=f'Return #{ret.pk}: test refund ₹{record.amount/100:.2f} processed by gateway.',audience='customer',recipient_email=ret.requested_by.email,notification_type='order',source='return-approval',link='/orders',metadata={'return_request_id':ret.pk},created_by=actor)
