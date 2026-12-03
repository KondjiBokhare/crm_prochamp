import io
import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet
from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings

from accounts.models import Organization
from crm.models import AuditLog, AuditChainHead


@override_settings(AUDIT_INTEGRITY_KEY='retention-test-signing-key')
class AuditRetentionCommandTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Retention tenant')
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        env = patch.dict(os.environ, {'AUDIT_BACKUP_KEY': Fernet.generate_key().decode()})
        env.start()
        self.addCleanup(env.stop)
        self.first = self.append()
        self.path = Path(temp.name) / 'trusted.enc'
        call_command('backup_audit_logs', '--organization-id', str(self.org.pk), '--output', str(self.path), '--initialize', stdout=io.StringIO())

    def append(self):
        return AuditLog.objects.create(organization=self.org, action='CREATE', entity_type='Product', description='Original')

    def review(self, *extra, org=None):
        output = io.StringIO()
        call_command('review_audit_retention', '--organization-id', str(org or self.org.pk), '--trusted-backup', str(self.path), '--retention-days', '365', *extra, stdout=output)
        return json.loads(output.getvalue())

    def test_report_preserves_records_head_and_archive(self):
        self.append()
        records = list(AuditLog.objects.filter(organization=self.org).values())
        head = AuditChainHead.objects.filter(organization=self.org).values().get()
        original = self.path.read_bytes()
        report = self.review('--fail-if-action-required')
        self.assertEqual(report['verified_archive_records'], 1)
        self.assertEqual(report['unarchived_records'], 1)
        self.assertFalse(report['deletion_permitted'])
        self.assertEqual(list(AuditLog.objects.filter(organization=self.org).values()), records)
        self.assertEqual(AuditChainHead.objects.filter(organization=self.org).values().get(), head)
        self.assertEqual(self.path.read_bytes(), original)

    def test_wrong_tenant_and_modified_live_record_rejected(self):
        other = Organization.objects.create(name='Other retention tenant')
        with self.assertRaises(CommandError):
            self.review(org=other.pk)
        AuditLog.objects.filter(pk=self.first.pk).update(description='Tampered')
        with self.assertRaises(CommandError):
            self.review()

    def test_corrupt_trusted_archive_rejected(self):
        self.path.write_bytes(b'invalid')
        with self.assertRaises(CommandError):
            self.review()
