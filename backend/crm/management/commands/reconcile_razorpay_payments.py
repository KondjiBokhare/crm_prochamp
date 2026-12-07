import time
from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from crm.razorpay_service import enabled
from crm.razorpay_reconciliation import reconcile_batch, scoped_receipts
from crm import razorpay_demo_scope as demo
from crm.models import RazorpayAttempt, RazorpayWebhookReceipt, RazorpayRefund
from crm.order_fulfillment_approvals import refund_enabled
from crm.razorpay_refunds import reconcile_refunds


class Command(BaseCommand):
    help = 'Test-only Razorpay reconciliation; --watch runs in the foreground.'

    def add_arguments(self, parser):
        parser.add_argument('--watch', action='store_true')
        parser.add_argument('--interval', type=int, default=30)
        parser.add_argument('--limit', type=int, default=10)

    def handle(self, *args, **options):
        if not enabled():
            raise CommandError('Enable authorized Razorpay test settings and credentials first.')
        if demo.active():
            call_command('check_razorpay_demo', stdout=self.stdout, stderr=self.stderr)
        if not 15 <= options['interval'] <= 300 or not 1 <= options['limit'] <= 50:
            raise CommandError('Use interval 15–300 seconds and limit 1–50.')
        try:
            while True:
                close_old_connections()
                counts = reconcile_batch(options['limit'])
                if refund_enabled():
                    counts.update(reconcile_refunds(options['limit']))
                    counts['refunds_review'] = demo.allocations(RazorpayRefund.objects.filter(state='REVIEW'), 'attempt__allocation__').count()
                    counts['refunds_unresolved'] = demo.allocations(RazorpayRefund.objects.filter(state='CREATING'), 'attempt__allocation__').count()
                review = scoped_receipts(RazorpayWebhookReceipt.objects.filter(state='REVIEW')).count()
                creating = demo.allocations(RazorpayAttempt.objects.filter(state='CREATING'), 'allocation__').count()
                self.stdout.write(f"{counts}; inbox review={review}; unresolved creation={creating}")
                if not options['watch']:
                    break
                time.sleep(options['interval'])
        except KeyboardInterrupt:
            self.stdout.write('Reconciliation stopped.')
