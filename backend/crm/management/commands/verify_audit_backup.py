import os
from django.core.management.base import BaseCommand, CommandError
from crm.audit_backup_format import BackupError, cipher_from_key, read_archive, verify_archive
from crm.audit_integrity import signing_key, verify_audit_chain


class Command(BaseCommand):
    help = 'Authenticate and verify a tenant audit archive; optionally compare its checkpoint to the live chain.'

    def add_arguments(self, parser):
        parser.add_argument('--organization-id', type=int, required=True)
        parser.add_argument('--input', required=True)
        parser.add_argument('--against-database', action='store_true')

    def handle(self, *args, **options):
        org = options['organization_id']
        try:
            cipher = cipher_from_key(os.environ.get('AUDIT_BACKUP_KEY'))
            checkpoint = verify_archive(read_archive(options['input'], cipher), org, signing_key())
        except BackupError as exc:
            raise CommandError(str(exc)) from None
        except OSError:
            raise CommandError('Cannot read encrypted archive.') from None
        self.stdout.write(self.style.SUCCESS(f'ARCHIVE_VERIFIED organization={org} records={checkpoint[0]} digest={checkpoint[1]}'))
        if options['against_database']:
            result = verify_audit_chain(org, checkpoint=checkpoint)
            if result['status'] != 'VERIFIED':
                raise CommandError(f"Live chain verification failed: {result['reason']}. Preserve evidence; do not reseal.")
            self.stdout.write(self.style.SUCCESS(f"CHECKPOINT_VERIFIED live_records={result['verified_count']}"))
