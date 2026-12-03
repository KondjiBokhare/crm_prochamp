"""Durable receipts for committed approval actions, never an authorization grant.

Call lookup/save inside the same tenant-locked transaction as the business write.
Only validated non-secret payloads are fingerprinted; no OTP/token is persisted.
"""
import hashlib
import json
import uuid

from rest_framework.exceptions import APIException, ValidationError
from .models import ApprovalActionReceipt


class IdempotencyConflict(APIException):
    status_code = 409
    default_detail = 'This request ID was already used for a different operation. Refresh before submitting again.'


def request_identity(request, operation, validated_data):
    raw = request.headers.get('Idempotency-Key')
    if raw is None:
        return None  # Legacy clients still have domain duplicate/state guards.
    try:
        key = uuid.UUID(raw)
        if len(raw) != 36 or key.version != 4 or str(key) != raw.lower():
            raise ValueError
    except (ValueError, AttributeError):
        raise ValidationError('Idempotency-Key must be a UUID version 4.') from None
    canonical = json.dumps([operation, validated_data], sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return key, hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def find_receipt(org_id, actor_id, identity):
    if identity is None:
        return None
    key, fingerprint = identity
    receipt = ApprovalActionReceipt.objects.select_related('approval').filter(
        organization_id=org_id, actor_id=actor_id, key=key).first()
    if receipt and receipt.fingerprint != fingerprint:
        raise IdempotencyConflict()
    return receipt


def record_receipt(org_id, actor_id, identity, approval, response_status):
    if identity is None:
        return
    key, fingerprint = identity
    ApprovalActionReceipt.objects.create(organization_id=org_id, actor_id=actor_id,
        key=key, fingerprint=fingerprint, approval=approval, response_status=response_status)
