"""Capture an exact tenant audit snapshot under the existing chain-head lock."""
from django.db import transaction
from .audit_integrity import signing_key
from .audit_backup_format import (
    BackupError, FORMAT, MAX_PLAINTEXT, MAX_RECORDS, ROW_FIELDS, encode_json, verify_archive,
)


def capture_archive(organization_id, *, previous_checkpoint=None, using='default'):
    from .models import AuditChainHead, AuditLog
    key = signing_key()
    with transaction.atomic(using=using):
        head = AuditChainHead.objects.using(using).select_for_update().filter(organization_id=organization_id).first()
        if head is None or not 1 <= head.sequence <= MAX_RECORDS:
            raise BackupError('Missing, empty or oversized audit chain; no backup published.')
        logs = AuditLog.objects.using(using).filter(organization_id=organization_id)
        if logs.count() != head.sequence:
            raise BackupError('Audit record count mismatch; preserve evidence.')
        archive = {'format': FORMAT, 'organization_id': organization_id,
                   'head': {'sequence': head.sequence, 'digest': head.digest, 'signature': head.signature}, 'records': []}
        size = len(encode_json(archive))
        for row in logs.order_by('integrity_sequence', 'pk').iterator(chunk_size=500):
            entry = {field: getattr(row, field) for field in ROW_FIELDS}
            entry['created_at'] = row.created_at.isoformat()
            if entry['ip_address'] is not None:
                entry['ip_address'] = str(entry['ip_address'])
            size += len(encode_json(entry)) + 1
            if size > MAX_PLAINTEXT or len(archive['records']) >= MAX_RECORDS:
                raise BackupError('Archive exceeds bounded backup size; no backup published.')
            archive['records'].append(entry)
        sequence, _ = verify_archive(archive, organization_id, key)
        if previous_checkpoint is not None:
            old_sequence, old_digest = previous_checkpoint
            if (old_sequence > sequence or old_sequence < 1 or
                    archive['records'][old_sequence - 1]['integrity_digest'] != old_digest):
                raise BackupError('Trusted external checkpoint is missing or different; possible rollback.')
        return archive
