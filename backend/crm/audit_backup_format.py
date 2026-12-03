"""Versioned encrypted audit archive; no Django or database access here."""
import base64
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

from cryptography.fernet import Fernet, InvalidToken
from .audit_integrity_v1 import GENESIS, equal_digest, head_digest, record_digest

MAX_RECORDS = 100_000
MAX_PLAINTEXT = 64 * 1024 * 1024
MAX_TOKEN = 90 * 1024 * 1024
FORMAT = 'techgear-audit-backup-v1'
ROW_FIELDS = frozenset(('pk', 'organization_id', 'user_id', 'action', 'entity_type',
                        'entity_id', 'description', 'ip_address', 'created_at',
                        'integrity_sequence', 'integrity_previous', 'integrity_digest'))


class BackupError(ValueError):
    pass


def encode_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode('utf-8')


def cipher_from_key(key):
    try:
        if not isinstance(key, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}=', key):
            raise ValueError
        raw = base64.urlsafe_b64decode(key)
        if len(raw) != 32 or base64.urlsafe_b64encode(raw).decode('ascii') != key:
            raise ValueError
        return Fernet(key.encode('ascii'))
    except (ValueError, TypeError):
        raise BackupError('Set AUDIT_BACKUP_KEY to a dedicated Fernet key.') from None


def verify_archive(archive, organization_id, signing_key):
    """Authenticate every original signed field and return the external checkpoint."""
    try:
        if (type(organization_id) is not int or organization_id < 1 or
                set(archive) != {'format', 'organization_id', 'head', 'records'} or
                archive['format'] != FORMAT or type(archive['organization_id']) is not int or
                archive['organization_id'] != organization_id):
            raise BackupError('Archive format or organization mismatch.')
        head, records = archive['head'], archive['records']
        if (set(head) != {'sequence', 'digest', 'signature'} or type(head['sequence']) is not int or
                not isinstance(records, list) or not 1 <= len(records) <= MAX_RECORDS or
                head['sequence'] != len(records)):
            raise BackupError('Archive record count or head is invalid.')
        previous = GENESIS
        seen = set()
        for sequence, row in enumerate(records, 1):
            if (set(row) != ROW_FIELDS or type(row['organization_id']) is not int or
                    row['organization_id'] != organization_id or type(row['pk']) is not int or
                    row['pk'] < 1 or row['pk'] in seen or type(row['integrity_sequence']) is not int or
                    row['integrity_sequence'] != sequence or
                    not equal_digest(row['integrity_previous'], previous) or
                    (row['user_id'] is not None and (type(row['user_id']) is not int or row['user_id'] < 1)) or
                    any(not isinstance(row[f], str) for f in ('action', 'entity_type', 'entity_id', 'description', 'created_at')) or
                    (row['ip_address'] is not None and not isinstance(row['ip_address'], str))):
                raise BackupError('Archive record identity or chain link is invalid.')
            seen.add(row['pk'])
            restored = SimpleNamespace(**row)
            restored.created_at = datetime.fromisoformat(row['created_at'])
            expected = record_digest(signing_key, restored, sequence, previous)
            if not equal_digest(row['integrity_digest'], expected):
                raise BackupError('Archive record signature mismatch.')
            previous = expected
        if (not equal_digest(head['digest'], previous) or
                not equal_digest(head['signature'], head_digest(signing_key, organization_id, len(records), previous))):
            raise BackupError('Archive head signature mismatch.')
        return len(records), previous
    except BackupError:
        raise
    except (AttributeError, KeyError, TypeError, ValueError, UnicodeError, OverflowError):
        raise BackupError('Invalid archive structure.') from None


def encrypt_archive(archive, cipher):
    payload = encode_json(archive)
    if len(payload) > MAX_PLAINTEXT:
        raise BackupError('Archive exceeds the bounded backup size.')
    return cipher.encrypt(payload)


def read_archive(path, cipher):
    try:
        with Path(path).open('rb') as source:
            token = source.read(MAX_TOKEN + 1)
        if len(token) > MAX_TOKEN:
            raise BackupError('Encrypted archive exceeds the size limit.')
        payload = cipher.decrypt(token)
        if len(payload) > MAX_PLAINTEXT:
            raise BackupError('Archive exceeds the bounded backup size.')
        return json.loads(payload)
    except (InvalidToken, UnicodeError, ValueError, RecursionError) as exc:
        if isinstance(exc, BackupError):
            raise
        raise BackupError('Archive authentication or decoding failed.') from None


def publish_new_file(path, encrypted):
    """Publish a complete encrypted file without replacing an existing checkpoint.

    Hard-link publication is atomic on supporting filesystems, including NTFS.
    Fail closed rather than falling back to a destructive overwrite.
    """
    target = Path(path)
    fd, temp = tempfile.mkstemp(prefix='.audit-encrypted-', dir=target.parent)
    try:
        with os.fdopen(fd, 'wb') as out:
            out.write(encrypted)
            out.flush()
            os.fsync(out.fileno())
        os.link(temp, target)
    finally:
        os.unlink(temp)
    if os.name == 'posix':
        directory = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
