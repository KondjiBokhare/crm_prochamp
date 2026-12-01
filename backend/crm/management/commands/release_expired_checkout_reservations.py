from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone
from crm.checkout_service import release_expired_reservation
from crm.models import CheckoutAllocation


class Command(BaseCommand):
    help = 'Release expired local unpaid checkout test holds (never live gateway payments).'

    def handle(self, *args, **options):
        from django.conf import settings
        from django.db import connection
        if not settings.DEBUG or connection.vendor != 'postgresql':
            raise CommandError('This release command is restricted to local PostgreSQL test reservations.')
        rows = list(CheckoutAllocation.objects.filter(state=CheckoutAllocation.State.HELD,
            expires_at__lte=timezone.now()).order_by('organization_id', 'pk').values_list('organization_id', 'pk'))
        released = 0
        for org_id, pk in rows:
            released += int(release_expired_reservation(org_id, pk))
        self.stdout.write(self.style.SUCCESS(f'Released {released} expired unpaid test reservation(s).'))
