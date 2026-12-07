"""Read-only activation checks; never create or copy production records."""
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from accounts.models import Organization, User
from config.razorpay_demo import demo_mode_allowed
from crm import razorpay_demo_scope as demo
from crm.razorpay_service import enabled
from crm.razorpay_reconciliation import webhook_enabled
from crm.returned_refunds import enabled as return_refund_enabled


class Command(BaseCommand):
    help = 'Check demo organization, buyer identities and payment policies; no gateway requests.'

    def add_arguments(self, parser):
        parser.add_argument('--if-enabled', action='store_true')

    def handle(self, *args, **options):
        if not demo.active() and options['if_enabled']:
            return
        if not (demo_mode_allowed(settings) and enabled() and webhook_enabled() and return_refund_enabled()):
            raise CommandError('Secure demo gateway policies are not ready.')
        if not settings.AUDIT_INTEGRITY_KEY:
            raise CommandError('Existing audit integrity key is required.')
        if not Organization.objects.filter(pk=settings.RAZORPAY_PRIMARY_ORGANIZATION_ID).exists():
            raise CommandError('Primary organization does not exist.')
        target = Organization.objects.filter(pk=settings.RAZORPAY_DEMO_ORGANIZATION_ID)
        if not getattr(settings, 'RAZORPAY_DEMO_SHARED_ORGANIZATION', False):
            target = target.filter(name__istartswith='Demo ')
        if not target.exists():
            raise CommandError('Configured demo organization does not exist or is not eligible.')
        if getattr(settings, 'RAZORPAY_DEMO_SHARED_ORGANIZATION', False):
            self.stdout.write(self.style.WARNING('Academic shared organization: test orders affect existing stock, coupons and reporting. No real fulfillment.'))
        if getattr(settings, 'RAZORPAY_DEMO_ALL_CUSTOMERS', False):
            self.stdout.write(self.style.WARNING('All eligible customers in the academic organization can check out when open; no buyer IDs required.'))
        buyers = settings.RAZORPAY_DEMO_CUSTOMER_IDS
        if User.objects.filter(pk__in=buyers, organization_id=settings.RAZORPAY_DEMO_ORGANIZATION_ID,
                role=User.Role.CUSTOMER, is_active=True, is_staff=False, is_superuser=False,
                security_locked_at__isnull=True).count() != len(buyers):
            raise CommandError('Demo allowlist contains an ineligible customer.')
        self.stdout.write(self.style.SUCCESS('Demo preflight passed. Gateway scope and signed delivery still require verification.'))
