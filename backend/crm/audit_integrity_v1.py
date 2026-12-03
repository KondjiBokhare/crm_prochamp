"""Versioned canonical format. Keep v1 stable, including for historical migrations."""
import hashlib
import hmac
import ipaddress
import json
from datetime import timezone

GENESIS = '0' * 64


def derive_key(secret):
    if not isinstance(secret, str) or not secret:
        raise ValueError('Audit integrity key is missing.')
    return hmac.new(secret.encode('utf-8'), b'techgear/audit-integrity/v1', hashlib.sha256).digest()


def _mac(key, values):
    payload = json.dumps(values, ensure_ascii=False, separators=(',', ':'), allow_nan=False)
    return hmac.new(key, payload.encode('utf-8'), hashlib.sha256).hexdigest()


def record_digest(key, row, sequence, previous):
    stamp = row.created_at
    if stamp.tzinfo is None:
        raise ValueError('Audit timestamps must be timezone-aware.')
    ip = str(ipaddress.ip_address(row.ip_address)) if row.ip_address else None
    return _mac(key, ['audit-record-v1', row.organization_id, sequence, previous,
                      row.pk, row.user_id, row.action, row.entity_type, row.entity_id,
                      row.description, ip, stamp.astimezone(timezone.utc).isoformat(timespec='microseconds')])


def head_digest(key, organization_id, sequence, digest):
    return _mac(key, ['audit-head-v1', organization_id, sequence, digest])


def equal_digest(left, right):
    return isinstance(left, str) and isinstance(right, str) and hmac.compare_digest(left.encode('utf-8'), right.encode('utf-8'))
