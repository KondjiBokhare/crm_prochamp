"""Operator-only encrypted archive creation. No HTTP endpoint or restore writes."""
import os
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from crm.audit_backup import capture_archive
from crm.audit_backup_format import (
    BackupError, cipher_from_key, encrypt_archive, publish_new_file, read_archive, verify_archive,
)
from crm.audit_integrity import signing_key


class Command(BaseCommand):
    help = 'Create a verified, encrypted tenant audit archive without overwriting an existing backup.'

    def add_arguments(self, parser):
        parser.add_argument('--organization-id', type=int, required=True)
        parser.add_argument('--output', required=True)
        mode = parser.add_mutually_exclusive_group(required=True)
        mode.add_argument('--initialize', action='store_true', help='Explicit first trusted baseline only.')
        mode.add_argument('--previous-backup', help='Latest independently retained encrypted archive.')

    def handle(self, *args, **options):
        org = options['organization_id']
        target = Path(options['output'])
        if org < 1:
            raise CommandError('Organization ID must be positive.')
        if os.path.lexists(target):
            raise CommandError('Output already exists; choose a new file.')
        try:
            cipher = cipher_from_key(os.environ.get('AUDIT_BACKUP_KEY'))
            checkpoint = None
            if options['previous_backup']:
                previous = read_archive(options['previous_backup'], cipher)
                checkpoint = verify_archive(previous, org, signing_key())
            archive = capture_archive(org, previous_checkpoint=checkpoint)
            encrypted = encrypt_archive(archive, cipher)
            # Publish encrypted bytes only, then read back and verify the written file.
            publish_new_file(target, encrypted)
            restored = read_archive(target, cipher)
            sequence, digest = verify_archive(restored, org, signing_key())
            if (sequence, digest) != (archive['head']['sequence'], archive['head']['digest']):
                raise BackupError('Published archive differs from the captured snapshot.')
        except BackupError as exc:
            raise CommandError(str(exc)) from None
        except OSError:
            raise CommandError('Archive file I/O failed; inspect destination before retrying. No overwrite attempted.') from None
        self.stdout.write(self.style.SUCCESS(f'BACKUP_VERIFIED organization={org} records={sequence} digest={digest}'))
