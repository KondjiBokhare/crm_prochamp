"""Tenant-scoped append and explicit integrity verification."""
import re
from django.conf import settings
from django.db import router, transaction
from django.utils import timezone
from .audit_integrity_v1 import GENESIS, derive_key, equal_digest, head_digest, record_digest

WEB_VERIFY_LIMIT = 10000


class AuditIntegrityError(RuntimeError):
    pass


def signing_key():
    return derive_key(getattr(settings, 'AUDIT_INTEGRITY_KEY', '') or settings.SECRET_KEY)


def _valid_head(key, head):
    return (head.sequence >= 0 and bool(re.fullmatch(r'[0-9a-f]{64}', head.digest)) and
            (head.sequence != 0 or head.digest == GENESIS) and
            equal_digest(head.signature, head_digest(key, head.organization_id, head.sequence, head.digest)))


def append_audit_log(row, save, kwargs):
    """Seal the insert and advance its head in one DB transaction.

    Every normal model insert is serialized by the organization-specific head row.
    Direct SQL and bulk writes are not supported writers; verification detects them.
    """
    from .models import AuditLog, AuditChainHead
    if not row._state.adding or kwargs.get('force_update') or kwargs.get('update_fields') is not None:
        raise AuditIntegrityError('Audit records are append-only.')
    using = kwargs.get('using') or router.db_for_write(AuditLog, instance=row)
    kwargs = dict(kwargs, using=using, force_insert=True)
    key = signing_key()
    logs = AuditLog.objects.using(using)
    heads = AuditChainHead.objects.using(using)
    with transaction.atomic(using=using):
        head, created = heads.select_for_update().get_or_create(
            organization_id=row.organization_id,
            defaults={'sequence': 0, 'digest': GENESIS,
                      'signature': head_digest(key, row.organization_id, 0, GENESIS)},
        )
        if created and logs.filter(organization_id=row.organization_id).exists():
            raise AuditIntegrityError('Audit chain head is missing; do not reinitialize existing history.')
        if not _valid_head(key, head):
            raise AuditIntegrityError('Audit chain head or signing key is invalid.')
        # The normal insert must happen first: DB-generated id and timestamp are signed.
        row.integrity_sequence = head.sequence + 1
        row.integrity_previous = head.digest
        row.integrity_digest = ''
        result = save(**kwargs)
        stored = logs.get(pk=row.pk)
        row.integrity_digest = record_digest(key, stored, row.integrity_sequence, row.integrity_previous)
        logs.filter(pk=row.pk).update(integrity_digest=row.integrity_digest)
        head.sequence = row.integrity_sequence
        head.digest = row.integrity_digest
        head.signature = head_digest(key, row.organization_id, head.sequence, head.digest)
        head.save(using=using, update_fields=['sequence', 'digest', 'signature'])
        return result


def verify_audit_chain(organization_id, *, using='default', limit=None, checkpoint=None):
    """Verify an entire tenant chain, or return an explicit non-verified state.

    PostgreSQL row locking gives a stable view against supported concurrent writers.
    A trusted external (sequence, digest) checkpoint detects rollback past that point.
    """
    from .models import AuditLog, AuditChainHead
    key = signing_key()
    logs = AuditLog.objects.using(using).filter(organization_id=organization_id)
    heads = AuditChainHead.objects.using(using).select_for_update()
    with transaction.atomic(using=using):
        head = heads.filter(organization_id=organization_id).first()
        if head is None:
            if not logs.exists():
                return _result('FAILED' if checkpoint else 'EMPTY', 'CHECKPOINT_MISSING' if checkpoint else 'NO_RECORDS', 0, 0)
            # A first writer may have committed between our initial reads.
            head = heads.filter(organization_id=organization_id).first()
            if head is None:
                return _result('FAILED', 'MISSING_HEAD', logs.count(), 0)
        count = logs.count()
        if not _valid_head(key, head):
            return _result('FAILED', 'HEAD_OR_KEY_INVALID', count, 0)
        if count != head.sequence:
            return _result('FAILED', 'COUNT_MISMATCH', count, 0)
        if checkpoint and head.sequence < checkpoint[0]:
            return _result('FAILED', 'CHECKPOINT_MISSING', count, 0)
        if limit is not None and count > limit:
            return _result('LIMIT', 'FULL_CHECK_REQUIRED', count, 0)
        previous = GENESIS
        checked = 0
        for row in logs.order_by('integrity_sequence', 'pk').iterator(chunk_size=500):
            sequence = checked + 1
            if row.integrity_sequence != sequence or not equal_digest(row.integrity_previous, previous):
                return _result('FAILED', 'CHAIN_LINK_MISMATCH', count, checked)
            try:
                expected = record_digest(key, row, sequence, previous)
            except (ValueError, TypeError, UnicodeError):
                return _result('FAILED', 'INVALID_RECORD', count, checked)
            if not equal_digest(row.integrity_digest, expected):
                return _result('FAILED', 'RECORD_DIGEST_MISMATCH', count, checked)
            if checkpoint and sequence == checkpoint[0] and not equal_digest(expected, checkpoint[1]):
                return _result('FAILED', 'CHECKPOINT_MISMATCH', count, checked)
            previous = expected
            checked = sequence
        if checked != count or not equal_digest(previous, head.digest):
            return _result('FAILED', 'HEAD_MISMATCH', count, checked)
        return _result('VERIFIED' if count else 'EMPTY', 'OK' if count else 'NO_RECORDS', count, checked, previous)


def _result(status, reason, count, checked, digest=None):
    return {'status': status, 'reason': reason, 'record_count': count,
            'verified_count': checked, 'head_digest': digest, 'checked_at': timezone.now().isoformat()}
