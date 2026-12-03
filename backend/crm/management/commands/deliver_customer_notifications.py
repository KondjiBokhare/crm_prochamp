import time
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from crm.notification_email import process_pending


class Command(BaseCommand):
    help = 'Deliver queued customer notification emails; use --watch for a dedicated worker.'

    def add_arguments(self, parser):
        parser.add_argument('--watch', action='store_true')

    def handle(self, *args, **options):
        if not settings.CUSTOMER_NOTIFICATION_EMAIL_ENABLED:
            raise CommandError('Set CUSTOMER_NOTIFICATION_EMAIL_ENABLED=true before starting delivery.')
        while True:
            close_old_connections()
            count = process_pending()
            if count or not options['watch']:
                self.stdout.write(f'Processed {count} queued delivery attempt(s).')
            if not options['watch']:
                return
            time.sleep(5)
