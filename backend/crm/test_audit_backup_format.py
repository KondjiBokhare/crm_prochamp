"""Run with python -m unittest crm.test_audit_backup_format (no Django needed)."""
import copy
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from cryptography.fernet import Fernet
from .audit_backup_format import (BackupError, FORMAT, cipher_from_key, encrypt_archive,
                                  publish_new_file, read_archive, verify_archive)
from .audit_integrity_v1 import GENESIS, derive_key, head_digest, record_digest


class AuditBackupFormatTests(unittest.TestCase):
    def setUp(self):
        self.key = derive_key('test-only-signing-secret')
        self.cipher = cipher_from_key(Fernet.generate_key().decode())
        row = {'pk': 3, 'organization_id': 1, 'user_id': None, 'action': 'CREATE',
               'entity_type': 'Product', 'entity_id': '42', 'description': 'Private evidence',
               'ip_address': '127.0.0.1', 'created_at': datetime(2026, 1, 1, tzinfo=timezone.utc).isoformat(),
               'integrity_sequence': 1, 'integrity_previous': GENESIS}
        obj = SimpleNamespace(**row)
        obj.created_at = datetime.fromisoformat(row['created_at'])
        digest = record_digest(self.key, obj, 1, GENESIS)
        row['integrity_digest'] = digest
        self.archive = {'format': FORMAT, 'organization_id': 1,
                        'head': {'sequence': 1, 'digest': digest, 'signature': head_digest(self.key, 1, 1, digest)},
                        'records': [row]}

    def test_round_trip_and_no_plaintext_or_overwrite(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'backup.enc'
            token = encrypt_archive(self.archive, self.cipher)
            publish_new_file(path, token)
            self.assertNotIn(b'Private evidence', path.read_bytes())
            self.assertEqual(verify_archive(read_archive(path, self.cipher), 1, self.key), (1, self.archive['head']['digest']))
            with self.assertRaises(FileExistsError):
                publish_new_file(path, b'new')
            self.assertEqual(path.read_bytes(), token)
            self.assertEqual(list(Path(temp).iterdir()), [path])

    def test_wrong_key_and_ciphertext_tamper(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'backup.enc'
            token = encrypt_archive(self.archive, self.cipher)
            path.write_bytes(token)
            with self.assertRaises(BackupError):
                read_archive(path, Fernet(Fernet.generate_key()))
            path.write_bytes(token[:32] + (b'A' if token[32:33] != b'A' else b'B') + token[33:])
            with self.assertRaises(BackupError):
                read_archive(path, self.cipher)

    def test_changed_record_even_if_reencrypted_is_rejected(self):
        modified = copy.deepcopy(self.archive)
        modified['records'][0]['description'] = 'Changed'
        with self.assertRaises(BackupError):
            verify_archive(modified, 1, self.key)

    def test_wrong_tenant_or_signing_key(self):
        for org, key in [(2, self.key), (1, derive_key('different'))]:
            with self.assertRaises(BackupError):
                verify_archive(self.archive, org, key)

    def test_missing_rows_and_changed_head(self):
        for field in ('records', 'head'):
            modified = copy.deepcopy(self.archive)
            if field == 'records':
                modified['records'] = []
            else:
                modified['head']['signature'] = GENESIS
            with self.assertRaises(BackupError):
                verify_archive(modified, 1, self.key)

    def test_missing_or_invalid_encryption_key(self):
        for key in (None, '', 'password', 'A'*43+'!'):
            with self.assertRaises(BackupError):
                cipher_from_key(key)
