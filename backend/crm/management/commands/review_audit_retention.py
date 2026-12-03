"""Operator-only audit retention review; never changes audit or archive data."""
import json
import os
from datetime import datetime, timezone

from django.core.management.base import BaseCommand, CommandError

from crm.audit_backup import capture_archive
from crm.audit_backup_format import BackupError, cipher_from_key, read_archive, verify_archive
from crm.audit_integrity import signing_key
from crm.audit_retention import retention_report, validate_days


class Command(BaseCommand):
    help = 'Review retention age and verified archive coverage without deleting or rewriting any records.'

    def add_arguments(self, parser):
        parser.add_argument('--organization-id', type=int, required=True)
        parser.add_argument('--trusted-backup', required=True, help='Latest independently retained encrypted archive.')
        parser.add_argument('--retention-days', type=int, required=True, help='Operator-approved minimum retention period.')
        parser.add_argument('--archive-interval-days', type=int, default=1)
        parser.add_argument('--fail-if-action-required', action='store_true', help='Nonzero exit for overdue unarchived records or future timestamps.')

    def handle(self, *args, **options):
        org = options['organization_id']
        if org < 1:
            raise CommandError('Organization ID must be positive.')
        try:
            days = validate_days(options['retention_days'], 'Retention days')
            interval = validate_days(options['archive_interval_days'], 'Archive interval days')
            cipher = cipher_from_key(os.environ.get('AUDIT_BACKUP_KEY'))
            archive = read_archive(options['trusted_backup'], cipher)
            checkpoint = verify_archive(archive, org, signing_key())
            del archive
            snapshot = capture_archive(org, previous_checkpoint=checkpoint)
            result = retention_report(snapshot, checkpoint[0], retention_days=days,
                                      archive_interval_days=interval, now=datetime.now(timezone.utc))
        except BackupError as exc:
            raise CommandError(str(exc)) from None
        except OSError:
            raise CommandError('Cannot read trusted encrypted archive.') from None
        self.stdout.write(json.dumps(result, sort_keys=True))
        if options['fail_if_action_required'] and result['status'] in ('ARCHIVE_UPDATE_REQUIRED', 'CLOCK_REVIEW_REQUIRED'):
            raise CommandError('Retention review requires operator action; no data changed.')
