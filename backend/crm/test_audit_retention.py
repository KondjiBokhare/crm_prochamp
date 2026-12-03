"""Pure retention classification tests; no Django required."""
import unittest
from datetime import datetime, timedelta, timezone

from .audit_backup_format import BackupError
from .audit_retention import retention_report


class AuditRetentionTests(unittest.TestCase):
    now = datetime(2026, 12, 3, tzinfo=timezone.utc)

    def report(self, ages, covered=1, days=365, interval=1):
        rows = [{'integrity_sequence': i, 'created_at': (self.now - timedelta(days=age)).isoformat()}
                for i, age in enumerate(ages, 1)]
        return retention_report({'organization_id': 1, 'records': rows}, covered,
                                retention_days=days, archive_interval_days=interval, now=self.now)

    def test_old_archived_rows_remain_non_deletable(self):
        report = self.report([400])
        self.assertEqual(report['status'], 'ARCHIVE_CURRENT')
        self.assertEqual(report['retention_age_archived_records'], 1)
        self.assertFalse(report['deletion_permitted'])

    def test_exact_retention_boundary_and_out_of_order_timestamps(self):
        report = self.report([10, 365, 366, 0.5])
        self.assertEqual(report['retention_age_unarchived_records'], 2)
        self.assertEqual(report['overdue_unarchived_records'], 2)
        self.assertEqual(report['status'], 'ARCHIVE_UPDATE_REQUIRED')

    def test_backup_interval_exact_boundary(self):
        self.assertEqual(self.report([3, 1])['status'], 'ARCHIVE_UPDATE_REQUIRED')
        self.assertEqual(self.report([3, 0.9])['status'], 'ARCHIVE_UPDATE_RECOMMENDED')

    def test_retention_age_requires_archival_even_with_long_interval(self):
        self.assertEqual(self.report([500, 365], interval=500)['status'], 'ARCHIVE_UPDATE_REQUIRED')

    def test_future_timestamp_requires_investigation_even_if_archived(self):
        result = self.report([-1])
        self.assertEqual(result['future_dated_records'], 1)
        self.assertEqual(result['status'], 'CLOCK_REVIEW_REQUIRED')

    def test_invalid_policy_or_checkpoint_fails_closed(self):
        for days in (0, -1, True, 36501, '365'):
            with self.assertRaises(BackupError):
                self.report([1], days=days)
        for covered in (0, 2, True):
            with self.assertRaises(BackupError):
                self.report([1], covered=covered)

    def test_naive_timestamp_rejected(self):
        with self.assertRaises(BackupError):
            retention_report({'organization_id': 1, 'records': [{'integrity_sequence': 1, 'created_at': '2026-01-01T00:00:00'}]},
                             1, retention_days=365, archive_interval_days=1, now=self.now)
