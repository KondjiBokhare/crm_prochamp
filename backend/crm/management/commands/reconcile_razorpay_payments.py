import time
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from crm.razorpay_service import enabled
from crm.razorpay_reconciliation import reconcile_batch
from crm.models import RazorpayAttempt, RazorpayWebhookReceipt


class Command(BaseCommand):
    help = 'Local test-only Razorpay reconciliation; --watch runs in the foreground.'

    def add_arguments(self, parser):
        parser.add_argument('--watch', action='store_true')
        parser.add_argument('--interval', type=int, default=30)
        parser.add_argument('--limit', type=int, default=10)

    def handle(self, *args, **options):
        if not enabled():
            raise CommandError('Enable local Razorpay test settings and credentials first.')
        if not 15 <= options['interval'] <= 300 or not 1 <= options['limit'] <= 50:
            raise CommandError('Use interval 15–300 seconds and limit 1–50.')
        try:
            while True:
                close_old_connections()
                counts = reconcile_batch(options['limit'])
                review = RazorpayWebhookReceipt.objects.filter(state='REVIEW').count()
                creating = RazorpayAttempt.objects.filter(state='CREATING').count()
                self.stdout.write(f"{counts}; inbox review={review}; unresolved creation={creating}")
                if not options['watch']:
                    break
                time.sleep(options['interval'])
        except KeyboardInterrupt:
            self.stdout.write('Reconciliation stopped.')
