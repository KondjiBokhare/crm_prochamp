"""Pure standard-library regression tests for the versioned signature format."""
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest import TestCase
from crm.audit_integrity_v1 import GENESIS, derive_key, equal_digest, head_digest, record_digest


class AuditIntegrityFormatTests(TestCase):
    def setUp(self):
        self.key = derive_key('test-only')
        self.row = SimpleNamespace(pk=7, organization_id=2, user_id=4, action='UPDATE',
            entity_type='Product', entity_id='15', description='मूल evidence', ip_address='2001:db8::1',
            created_at=datetime(2026, 12, 3, 0, 0, 0, 123456, tzinfo=timezone.utc))

    def test_canonical_time_and_ip(self):
        expected = record_digest(self.key, self.row, 1, GENESIS)
        self.row.created_at = self.row.created_at.astimezone(timezone(timedelta(hours=5, minutes=30)))
        self.row.ip_address = '2001:0db8:0:0:0:0:0:1'
        self.assertEqual(record_digest(self.key, self.row, 1, GENESIS), expected)
        self.assertEqual(len(expected), 64)

    def test_record_binds_every_audit_field_and_link(self):
        expected = record_digest(self.key, self.row, 1, GENESIS)
        changes = dict(pk=8, organization_id=3, user_id=None, action='DELETE', entity_type='Order',
            entity_id='16', description='Changed', ip_address=None, created_at=self.row.created_at + timedelta(microseconds=1))
        for name, value in changes.items():
            with self.subTest(field=name):
                row = SimpleNamespace(**vars(self.row)); setattr(row, name, value)
                self.assertNotEqual(record_digest(self.key, row, 1, GENESIS), expected)
        self.assertNotEqual(record_digest(self.key, self.row, 2, GENESIS), expected)
        self.assertNotEqual(record_digest(self.key, self.row, 1, '1'*64), expected)
        self.assertNotEqual(record_digest(derive_key('different'), self.row, 1, GENESIS), expected)

    def test_head_seal_is_tenant_sequence_and_digest_bound(self):
        digest = record_digest(self.key, self.row, 1, GENESIS)
        head = head_digest(self.key, 2, 1, digest)
        self.assertTrue(equal_digest(head, head_digest(self.key, 2, 1, digest)))
        self.assertFalse(equal_digest(head, head_digest(self.key, 3, 1, digest)))
        self.assertFalse(equal_digest(head, head_digest(self.key, 2, 2, digest)))
        self.assertFalse(equal_digest(head, head_digest(self.key, 2, 1, GENESIS)))
        self.assertFalse(equal_digest(head, digest))
        self.assertFalse(equal_digest(head, '非'))

    def test_empty_key_and_naive_timestamps_rejected(self):
        with self.assertRaises(ValueError): derive_key('')
        self.row.created_at = self.row.created_at.replace(tzinfo=None)
        with self.assertRaises(ValueError): record_digest(self.key, self.row, 1, GENESIS)
