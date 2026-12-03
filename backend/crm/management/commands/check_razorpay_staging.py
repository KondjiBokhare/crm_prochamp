"""Read-only preflight for a dedicated staging API and worker."""
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import connection
from crm.razorpay_service import enabled
from crm.razorpay_reconciliation import webhook_enabled
from crm.returned_refunds import enabled as return_refund_enabled
from config.razorpay_staging import staging_mode_allowed


class Command(BaseCommand):
    help = 'Check staging policy, database connectivity and dedicated quota infrastructure without issuing gateway requests.'

    def handle(self, *args, **options):
        if not staging_mode_allowed(settings):
            raise CommandError('Dedicated secure staging settings required.')
        if not (enabled() and webhook_enabled() and return_refund_enabled()):
            raise CommandError('Staging payment, webhook or refund policy unavailable.')
        with connection.cursor() as cursor:
            cursor.execute('SELECT 1')
        call_command('check_security_readiness', production=True, stdout=self.stdout, stderr=self.stderr)
        self.stdout.write(self.style.SUCCESS('Staging preflight passed. Gateway credentials and webhook delivery are not yet verified.'))
