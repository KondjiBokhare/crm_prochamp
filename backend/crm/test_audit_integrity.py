from concurrent.futures import ThreadPoolExecutor
from importlib import import_module
from threading import Barrier
from types import SimpleNamespace
from unittest import skipUnless
from unittest.mock import patch

from django.apps import apps
from django.db import connection, connections, transaction, close_old_connections
from django.test import TestCase, TransactionTestCase, override_settings
from rest_framework.test import APITestCase

from accounts.models import Organization, User
from crm.audit_integrity import AuditIntegrityError, verify_audit_chain
from crm.models import AuditChainHead, AuditLog


@override_settings(AUDIT_INTEGRITY_KEY='test-audit-integrity-key-not-production')
class AuditIntegrityTests(TestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Integrity tenant')
        self.other = Organization.objects.create(name='Independent integrity tenant')

    def append(self, org=None):
        return AuditLog.objects.create(organization=org or self.org, action='UPDATE', entity_type='Product', description='Original evidence')

    def test_independent_chains_and_checkpoint(self):
        first = self.append()
        checkpoint = (first.integrity_sequence, first.integrity_digest)
        second = self.append()
        foreign = self.append(self.other)
        self.assertEqual((first.integrity_sequence, second.integrity_sequence, foreign.integrity_sequence), (1, 2, 1))
        self.assertEqual(second.integrity_previous, first.integrity_digest)
        self.assertEqual(verify_audit_chain(self.org.pk, checkpoint=checkpoint)['verified_count'], 2)
        self.assertEqual(verify_audit_chain(self.other.pk)['status'], 'VERIFIED')
        self.assertEqual(verify_audit_chain(self.org.pk, checkpoint=(1, 'f'*64))['reason'], 'CHECKPOINT_MISMATCH')
        self.assertEqual(verify_audit_chain(self.org.pk, limit=1)['status'], 'LIMIT')

    def test_edit_and_direct_delete_detected(self):
        row = self.append()
        last = self.append()
        AuditLog.objects.filter(pk=row.pk).update(description='Altered evidence')
        self.assertEqual(verify_audit_chain(self.org.pk)['reason'], 'RECORD_DIGEST_MISMATCH')
        AuditLog.objects.filter(pk=row.pk).update(description='Original evidence')
        AuditLog.objects.filter(pk=last.pk).delete()
        self.assertEqual(verify_audit_chain(self.org.pk)['reason'], 'COUNT_MISMATCH')

    def test_missing_head_wrong_key_and_unsealed_insert(self):
        self.append()
        with override_settings(AUDIT_INTEGRITY_KEY='wrong-key'):
            self.assertEqual(verify_audit_chain(self.org.pk)['reason'], 'HEAD_OR_KEY_INVALID')
            with self.assertRaises(AuditIntegrityError):
                self.append()
        AuditLog.objects.bulk_create([AuditLog(organization=self.org, action='CREATE', entity_type='Product')])
        self.assertEqual(verify_audit_chain(self.org.pk)['reason'], 'COUNT_MISMATCH')
        AuditChainHead.objects.filter(organization=self.org).delete()
        self.assertEqual(verify_audit_chain(self.org.pk)['reason'], 'MISSING_HEAD')
        with self.assertRaises(AuditIntegrityError):
            self.append()
        self.assertFalse(AuditChainHead.objects.filter(organization=self.org).exists())

    def test_append_only_and_atomic_rollback(self):
        row = self.append()
        row.description = 'Overwrite'
        with self.assertRaises(AuditIntegrityError):
            row.save()
        with self.assertRaises(AuditIntegrityError):
            row.delete()
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                self.append()
                raise RuntimeError('Rollback business operation')
        self.assertEqual(verify_audit_chain(self.org.pk)['verified_count'], 1)
        with patch('crm.audit_integrity.record_digest', side_effect=RuntimeError('Seal failed')):
            with self.assertRaises(RuntimeError):
                self.append()
        self.assertEqual(verify_audit_chain(self.org.pk)['verified_count'], 1)

    def test_baseline_seals_legacy_records_without_rewriting_content(self):
        row = AuditLog.objects.bulk_create([AuditLog(organization=self.org, action='CREATE', entity_type='Legacy', description='Existing text')])[0]
        before = AuditLog.objects.get(pk=row.pk)
        migration = import_module('crm.migrations.0020_audit_integrity_chain')
        migration.seal_baseline(apps, SimpleNamespace(connection=connection))
        after = AuditLog.objects.get(pk=row.pk)
        self.assertEqual((after.created_at, after.description), (before.created_at, before.description))
        self.assertEqual(verify_audit_chain(self.org.pk)['status'], 'VERIFIED')

    def test_full_rollback_requires_trusted_checkpoint(self):
        first = self.append()
        head = AuditChainHead.objects.get(organization=self.org)
        second = self.append()
        checkpoint = (second.integrity_sequence, second.integrity_digest)
        AuditLog.objects.filter(pk=second.pk).delete()
        AuditChainHead.objects.filter(organization=self.org).update(sequence=head.sequence, digest=head.digest, signature=head.signature)
        self.assertEqual(verify_audit_chain(self.org.pk)['verified_count'], first.integrity_sequence)
        self.assertEqual(verify_audit_chain(self.org.pk, checkpoint=checkpoint)['reason'], 'CHECKPOINT_MISSING')


@override_settings(ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=False, AUDIT_INTEGRITY_KEY='api-test-integrity-key')
class AuditIntegrityAPITests(APITestCase):
    url = '/api/crm/audit-logs/integrity/'

    def test_only_organization_admin_can_check_own_chain(self):
        org = Organization.objects.create(name='API tenant')
        other = Organization.objects.create(name='Other API tenant')
        admin = User.objects.create_user(email='integrity-admin@example.com', role='ADMIN', organization=org)
        staff = User.objects.create_user(email='integrity-staff@example.com', role='OPERATIONS', organization=org, crm_permissions=['auditLogs'])
        row = AuditLog.objects.create(organization=org, user=staff, action='UPDATE', entity_type='Product')
        AuditLog.objects.create(organization=other, action='UPDATE', entity_type='Product')
        self.client.force_authenticate(staff)
        self.assertEqual(self.client.post(self.url, {}, format='json').status_code, 403)
        self.client.force_authenticate(admin)
        self.assertEqual(self.client.post(self.url, {'organization_id':other.pk}, format='json').status_code, 400)
        result = self.client.post(self.url, {}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        self.assertEqual(result.data['status'], 'VERIFIED')
        self.assertEqual(result.data['verified_count'], 1)
        self.assertNotIn('head_digest', result.data)
        self.assertIn('no-store', result['Cache-Control'])
        self.assertEqual(AuditLog.objects.filter(organization=org, action='READ').count(), 1)
        AuditLog.objects.filter(pk=row.pk).update(description='Tampered')
        result = self.client.post(self.url, {}, format='json')
        self.assertEqual(result.data['status'], 'FAILED')
        self.assertEqual(AuditLog.objects.filter(organization=org, action='READ').count(), 1)


@skipUnless(connection.vendor == 'postgresql', 'Requires PostgreSQL row locking')
@override_settings(AUDIT_INTEGRITY_KEY='concurrency-test-integrity-key')
class AuditIntegrityConcurrencyTests(TransactionTestCase):
    def test_concurrent_first_appends_share_one_chain(self):
        org = Organization.objects.create(name='Concurrent integrity tenant')
        barrier = Barrier(2, timeout=15)

        def worker():
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '10s'")
                barrier.wait()
                return AuditLog.objects.create(organization_id=org.pk, action='CREATE', entity_type='Product').integrity_sequence
            finally:
                connections.close_all()

        with ThreadPoolExecutor(max_workers=2) as pool:
            futures = [pool.submit(worker) for _ in range(2)]
            self.assertEqual(sorted(f.result(timeout=30) for f in futures), [1, 2])
        self.assertEqual(verify_audit_chain(org.pk)['status'], 'VERIFIED')
