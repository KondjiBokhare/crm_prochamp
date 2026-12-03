import re
from django.core.management.base import BaseCommand, CommandError
from accounts.models import Organization
from crm.audit_integrity import verify_audit_chain


class Command(BaseCommand):
    help = 'Read-only full audit chain verification for one organization; optionally verify a trusted external checkpoint.'

    def add_arguments(self, parser):
        parser.add_argument('--organization-id', type=int, required=True)
        parser.add_argument('--expected-sequence', type=int)
        parser.add_argument('--expected-digest')
        parser.add_argument('--record-alert', action='store_true', help='Record a separate security event on failure; default remains read-only.')

    def handle(self, *args, **options):
        org_id = options['organization_id']
        sequence, digest = options['expected_sequence'], options['expected_digest']
        if not Organization.objects.filter(pk=org_id).exists():
            raise CommandError('Organization not found.')
        if (sequence is None) != (digest is None) or (sequence is not None and (sequence < 1 or not re.fullmatch(r'[0-9a-f]{64}', digest))):
            raise CommandError('Supply both a positive expected sequence and a 64-character lowercase digest.')
        result = verify_audit_chain(org_id, checkpoint=(sequence, digest) if sequence is not None else None)
        self.stdout.write(f"{result['status']} organization={org_id} records={result['record_count']} verified={result['verified_count']} reason={result['reason']}")
        if result['status'] == 'FAILED':
            if options['record_alert']:
                from crm.security_alerts import record_event
                record_event(org_id, 0, 'AUDIT_INTEGRITY_FAILED')
            raise CommandError('Audit integrity failure. Preserve evidence and investigate; do not reseal.')
        if result['status'] == 'VERIFIED':
            self.stdout.write(f"Checkpoint: organization={org_id} sequence={result['verified_count']} digest={result['head_digest']}")
