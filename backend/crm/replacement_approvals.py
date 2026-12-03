"""Same-SKU, no-charge replacements. All writes under common tenant transaction lock."""
import hashlib
import json
import uuid
from django.utils import timezone
from django.conf import settings
from .business_approvals import ApprovalConflict
from .models import (SecureReturnDisposition, SecureReplacement, Order, OrderReturnRequest as Return,
    CheckoutAllocation as Allocation, CheckoutAllocationLine, StockMovement, Product,
    BusinessApprovalRequest as Approval, OrderActivityEvent, Notification, RazorpayAttempt)
from .services import create_audit_log

ACTION = 'AUTHORIZE_REPLACEMENT'
SOURCE = 'secure-replacement-v1'
METHOD = 'Replacement — no charge'
PAYMENT = 'No payment due — approved replacement'


def digest(data):
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(',', ':'), ensure_ascii=True).encode()).hexdigest()


def enabled():
    from .return_disposition import enabled as disposition_enabled
    return bool(getattr(settings, 'REPLACEMENT_APPROVAL_REQUIRED', False) and disposition_enabled())


def disposition_evidence(org_id, ret, evidence, lock=False):
    from .return_approvals import INSPECT, _matching_approval
    from .return_disposition import ACTION as DISPOSE
    item = ret.secure_item
    qs = SecureReturnDisposition.objects.filter(organization_id=org_id, inspection__receipt__item=item, product_id=evidence['product_id'])
    if lock:
        qs = qs.select_for_update()
    disposition = qs.first()
    if not disposition:
        raise ApprovalConflict('Approved inventory disposition required.')
    inspection, proof = disposition.inspection, disposition.approval
    inspection_fields = dict(inspection_reference=inspection.reference,identity_reference=inspection.identity_reference,
        saleable_quantity=inspection.saleable_quantity,damaged_quantity=inspection.damaged_quantity,
        hold_quantity=inspection.hold_quantity,findings=inspection.findings,identity_checked=True)
    ip = inspection.approval
    if (ip.organization_id != org_id or ip.module != 'returns' or ip.action != INSPECT or not _matching_approval(ip,evidence)
            or any(ip.payload.get(k)!=v for k,v in inspection_fields.items())):
        raise ApprovalConflict('Matching inspection evidence required.')
    counts = {k:getattr(disposition,k) for k in ('saleable_quantity','damaged_quantity','hold_quantity')}
    if (any(counts[k]!=inspection_fields[k] for k in counts) or sum(counts.values())!=item.quantity or counts['hold_quantity']!=0):
        raise ApprovalConflict('All returned units must be reconciled; quarantine requires review.')
    if (proof.organization_id!=org_id or proof.module!='inventory' or proof.action!=DISPOSE or proof.status!=Approval.Status.APPLIED
            or proof.result_id!=disposition.pk or not proof.decided_at or not proof.reviewer_id or not proof.approver_id
            or len({proof.maker_id,proof.reviewer_id,proof.approver_id})!=3
            or any(proof.payload.get(k)!=v for k,v in {**inspection_fields,'return_id':ret.pk,'receipt_id':evidence['receipt_id'],
                'inspection_id':inspection.pk,'inspection_approval_id':ip.pk,'product_id':evidence['product_id'],
                'received_quantity':item.quantity,'disposition_reference':disposition.reference,'segregation_confirmed':True}.items())):
        raise ApprovalConflict('Matching applied inventory disposition required.')
    movement = disposition.stock_movement
    if counts['saleable_quantity'] and (not movement or movement.organization_id!=org_id or movement.product_id!=disposition.product_id
            or movement.movement_type!='RETURN' or movement.quantity_delta!=counts['saleable_quantity'] or movement.stock_after-movement.stock_before!=movement.quantity_delta):
        raise ApprovalConflict('Stock disposition movement requires review.')
    return disposition, inspection, proof, ip, counts


def snapshot(org_id, return_id, lock=False):
    from .return_approvals import _snapshot, INSPECT, _matching_approval
    from .return_disposition import ACTION as DISPOSE
    from .inventory_approvals import MAX_STOCK
    if not enabled():
        raise ApprovalConflict('Replacement authorization is disabled.')
    ret, evidence = _snapshot(org_id, return_id, lock=lock, action=INSPECT, after_inspection=True)
    item = ret.secure_item
    if item.preferred_resolution != 'REPLACEMENT' or SecureReplacement.objects.filter(item=item).exists():
        raise ApprovalConflict('A replacement-only, unresolved return is required.')
    # No conflicting refund resolution or previous replacement can share this item.
    if Approval.objects.filter(organization_id=org_id,module='returns',payload__return_id=ret.pk,
            status__in=[Approval.Status.APPLIED, Approval.Status.PENDING_REVIEW, Approval.Status.PENDING_APPROVAL],
            action__icontains='REFUND').exists():
        raise ApprovalConflict('Conflicting financial resolution requires review.')
    disposition, inspection, proof, ip, counts = disposition_evidence(org_id, ret, evidence, lock=lock)
    products = Product.objects.filter(pk=disposition.product_id,organization_id=org_id,status=Product.ProductStatus.ACTIVE,
        category__organization_id=org_id,category__is_active=True)
    if lock:
        products=products.select_for_update(of=('self',))
    product=products.first()
    if not product or not item.quantity<=product.stock<=MAX_STOCK:
        raise ApprovalConflict('Insufficient active same-SKU stock for replacement.')
    original=ret.order
    address=original.crm_data.get('address')
    from .checkout_service import CheckoutAddress
    validator=CheckoutAddress(data=address)
    if not validator.is_valid():
        raise ApprovalConflict('Original address requires manual reconciliation.')
    evidence.update(disposition_id=disposition.pk,disposition_approval_id=proof.pk,inspection_id=inspection.pk,
        inspection_approval_id=ip.pk,**counts,sku=product.sku,stock_before=product.stock,stock_after=product.stock-item.quantity,
        product_updated_at=product.updated_at.isoformat(),address_fingerprint=digest(dict(validator.validated_data)),
        destination_city=validator.validated_data['city'],replacement_amount='0.00')
    evidence.pop('fingerprint',None)
    evidence['fingerprint']=digest(evidence)
    return (ret,product),evidence


def create_replacement(row, org, actor, validated):
    ret,product=validated
    item=ret.secure_item
    original=ret.order
    qty=item.quantity
    address=original.crm_data['address']
    old_item=next(v for v in original.crm_data['items'] if v['id']==product.pk)
    details={'source':SOURCE,'items':[{**old_item,'quantity':qty,'price':0,'mrp':0}], 'address':address,
        'paymentMethod':METHOD,'paymentStatus':PAYMENT,'subtotal':0,'discount':0,'couponDiscount':0,'couponCode':'','delivery':0,'total':0,
        'demoOnly':False,'legacyImported':False,'originalOrderNumber':original.order_number,'replacementReturnId':ret.pk}
    order=Order.objects.create(organization=org,customer=original.customer,source_user=original.source_user,
        order_number=f'TG-R-{uuid.uuid4().hex.upper()}',amount=0,status=Order.OrderStatus.CONFIRMED,order_date=timezone.now(),crm_data=details)
    allocation=Allocation.objects.create(organization=org,actor=original.source_user,order=order,key=uuid.uuid4(),fingerprint=digest(details),state=Allocation.State.COMMITTED)
    CheckoutAllocationLine.objects.create(allocation=allocation,product=product,quantity=qty)
    before=product.stock; product.stock-=qty; product.save(update_fields=['stock','updated_at'])
    movement=StockMovement.objects.create(organization=org,product=product,actor=actor,movement_type=StockMovement.MovementType.REPLACEMENT_ALLOCATE,
        quantity_delta=-qty,stock_before=before,stock_after=product.stock,reason=f'Replacement {order.order_number}; approval #{row.pk}.')
    replacement=SecureReplacement.objects.create(item=item,order=order,approval=row,stock_movement=movement)
    ret.status=Return.Status.REPLACEMENT_PENDING;ret.reviewed_by=actor;ret.resolution_note=f'Replacement order {order.order_number} authorized.'
    ret.save(update_fields=['status','reviewed_by','resolution_note','updated_at'])
    OrderActivityEvent.objects.create(organization=org,order=original,event_type=OrderActivityEvent.EventType.RETURN,message='No-charge replacement authorized.',metadata={'replacement_order_id':order.pk,'approval_id':row.pk},created_by=actor)
    create_audit_log(org,actor,'CREATE','SecureReplacement',replacement.pk,f'Replacement order {order.order_number} allocated under approval #{row.pk}.')
    if original.source_user.email:
        Notification.objects.create(organization=org,title='Replacement authorized',message=f'Your replacement order {order.order_number} is confirmed. No additional payment is due.',audience='customer',recipient_email=original.source_user.email,notification_type='order',source='return-approval',link='/orders',metadata={'return_request_id':ret.pk},created_by=actor)
    return replacement.pk


def validate_fulfillment(order, allocation, attempt):
    """Zero-price order cannot enter fulfillment without its durable authorization."""
    rep=SecureReplacement.objects.filter(order=order).select_related('item__return_request__order','approval','stock_movement').first()
    d=order.crm_data
    if not rep or attempt or order.amount!=0 or allocation.coupon_id or allocation.expires_at or allocation.fingerprint!=digest(d) or d.get('paymentMethod')!=METHOD or d.get('paymentStatus')!=PAYMENT:
        raise ApprovalConflict('Replacement allocation requires reconciliation.')
    ret=rep.item.return_request; original=ret.order; proof=rep.approval; movement=rep.stock_movement
    if (ret.organization_id!=order.organization_id or original.organization_id!=order.organization_id or ret.status!=Return.Status.REPLACEMENT_PENDING
            or original.customer_id!=order.customer_id or original.source_user_id!=order.source_user_id or rep.item.preferred_resolution!='REPLACEMENT'
            or d.get('replacementReturnId')!=ret.pk or d.get('originalOrderNumber')!=original.order_number
            or proof.organization_id!=order.organization_id or proof.module!='returns' or proof.action!=ACTION or proof.status!=Approval.Status.APPLIED or proof.result_id!=rep.pk
            or not proof.decided_at or not proof.reviewer_id or not proof.approver_id or len({proof.maker_id,proof.reviewer_id,proof.approver_id})!=3
            or proof.payload.get('return_id')!=ret.pk or proof.payload.get('quantity')!=rep.item.quantity or proof.payload.get('product_id')!=movement.product_id
            or movement.organization_id!=order.organization_id or movement.movement_type!=StockMovement.MovementType.REPLACEMENT_ALLOCATE
            or movement.product_id!=rep.item.allocation_line.product_id or movement.quantity_delta!=-rep.item.quantity
            or movement.stock_after-movement.stock_before!=movement.quantity_delta
            or list(allocation.lines.values_list('product_id','quantity'))!=[(movement.product_id,rep.item.quantity)]):
        raise ApprovalConflict('Replacement authorization evidence does not match.')
    return rep


def complete_delivery(order, org, actor):
    rep=SecureReplacement.objects.select_for_update().get(order=order)
    ret=Return.objects.select_for_update().get(pk=rep.item.return_request_id,organization=org,status=Return.Status.REPLACEMENT_PENDING)
    ret.status=Return.Status.CLOSED;ret.resolution_note=f'Replacement delivered: {order.order_number}.';ret.save(update_fields=['status','resolution_note','updated_at'])
    create_audit_log(org,actor,'UPDATE','OrderReturnRequest',ret.pk,'Replacement delivery completed; return closed.')
