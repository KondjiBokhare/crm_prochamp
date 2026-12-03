import io
import os
import tempfile
from pathlib import Path
from unittest.mock import patch
from cryptography.fernet import Fernet
from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from accounts.models import Organization
from crm.models import AuditChainHead, AuditLog


@override_settings(AUDIT_INTEGRITY_KEY='backup-test-signing-key')
class AuditBackupTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Backup tenant')
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        env = patch.dict(os.environ, {'AUDIT_BACKUP_KEY': Fernet.generate_key().decode()})
        env.start()
        self.addCleanup(env.stop)
        self.first = self.append()

    def append(self):
        return AuditLog.objects.create(organization=self.org, action='CREATE', entity_type='Product', description='Original')

    def backup(self, name, *args):
        path = Path(self.temp.name) / name
        call_command('backup_audit_logs', '--organization-id', str(self.org.pk), '--output', str(path), *args, stdout=io.StringIO())
        return path

    def verify(self, path, *args):
        out = io.StringIO()
        call_command('verify_audit_backup', '--organization-id', str(self.org.pk), '--input', str(path), *args, stdout=out)
        return out.getvalue()

    def test_backup_and_successor_preserve_database(self):
        first = self.backup('first.enc', '--initialize')
        self.assertIn('ARCHIVE_VERIFIED', self.verify(first))
        self.append()
        next_path = self.backup('next.enc', '--previous-backup', str(first))
        self.assertIn('CHECKPOINT_VERIFIED live_records=2', self.verify(next_path, '--against-database'))
        self.assertEqual(AuditLog.objects.filter(organization=self.org).count(), 2)
        with self.assertRaises(CommandError):
            self.backup('first.enc', '--initialize')

    def test_rollback_blocks_next_backup_and_live_verification(self):
        head = AuditChainHead.objects.get(organization=self.org)
        second = self.append()
        latest = self.backup('latest.enc', '--initialize')
        AuditLog.objects.filter(pk=second.pk).delete()
        AuditChainHead.objects.filter(organization=self.org).update(sequence=head.sequence, digest=head.digest, signature=head.signature)
        with self.assertRaises(CommandError):
            self.verify(latest, '--against-database')
        with self.assertRaises(CommandError):
            self.backup('rolled-back.enc', '--previous-backup', str(latest))
        self.assertFalse((Path(self.temp.name) / 'rolled-back.enc').exists())

    def test_modified_history_never_published(self):
        AuditLog.objects.filter(pk=self.first.pk).update(description='Altered')
        with self.assertRaises(CommandError):
            self.backup('bad.enc', '--initialize')
        self.assertFalse((Path(self.temp.name) / 'bad.enc').exists())
