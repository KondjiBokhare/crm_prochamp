from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from rest_framework.exceptions import APIException

from crm.models import RazorpayRefund
from crm.razorpay_refunds import recover_existing, require_recovery
from crm.razorpay_service import GatewayUnavailable


class Command(BaseCommand):
    help = 'Inspect or recover a local test refund. Never sends POST unless explicitly requested.'

    def add_arguments(self, parser):
        parser.add_argument('--refund-id', type=int, required=True)
        parser.add_argument('--reconcile', action='store_true', help='Apply authenticated existing refund evidence only.')
        parser.add_argument('--retry', action='store_true', help='Retry same approved test refund, bounded and idempotent.')
        parser.add_argument('--allow-legacy-retry', action='store_true', help='Confirm original receipt-based duplicate protection for a pre-migration claim.')

    def handle(self, *args, **options):
        if settings.SETTINGS_MODULE != 'config.local_postgres_settings':
            raise CommandError('Recovery is restricted to isolated local PostgreSQL settings.')
        if options['allow_legacy_retry'] and not options['retry']:
            raise CommandError('Legacy confirmation requires --retry.')
        if options['reconcile'] and options['retry']:
            raise CommandError('Select one operation: --reconcile or --retry.')
        pk = options['refund_id']
        try:
            row = RazorpayRefund.objects.select_related('attempt').get(pk=pk)
            require_recovery(row)
            if options['retry'] or options['reconcile']:
                result = recover_existing(pk, retry=options['retry'], allow_legacy=options['allow_legacy_retry'])
                self.stdout.write('Recovery result: ' + result)
                row.refresh_from_db()
        except RazorpayRefund.DoesNotExist:
            raise CommandError('Refund not found.') from None
        except GatewayUnavailable as exc:
            raise CommandError('Gateway check failed: ' + exc.diagnostic) from None
        except APIException as exc:
            raise CommandError(str(exc.detail)) from None
        self.stdout.write(str({'refund_id': row.pk, 'state': row.state, 'amount_paise': row.amount,
            'remote_id_present': bool(row.gateway_refund_id), 'idempotency_key_present': bool(row.idempotency_key),
            'recovery_attempts': row.recovery_attempts, 'diagnostic': row.last_diagnostic or 'NONE',
            'next_attempt_at': row.next_attempt_at.isoformat()}))
