"""Privileged operator-only provisioning; never exposed to tenant admin APIs."""
import logging
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from accounts.models import TotpDevice, User


logger = logging.getLogger(__name__)


class Command(BaseCommand):
    help = 'Grant or revoke recovery approval authority for an enrolled MANAGEMENT employee.'

    def add_arguments(self, parser):
        parser.add_argument('--email', required=True)
        parser.add_argument('--organization-id', required=True, type=int)
        parser.add_argument('--revoke', action='store_true')

    @transaction.atomic
    def handle(self, *args, **options):
        user = User.objects.select_for_update().filter(email__iexact=options['email'], organization_id=options['organization_id']).first()
        if not user:
            raise CommandError('No matching account in this organization.')
        grant = not options['revoke']
        if grant and (user.role != User.Role.MANAGEMENT or not user.is_active or user.security_locked_at or user.is_superuser or user.is_staff
                      or not TotpDevice.objects.filter(user=user, confirmed_at__isnull=False).exists()):
            raise CommandError('Grant requires an active, authenticator-enrolled MANAGEMENT employee without Django privileges.')
        user.security_recovery_approver = grant
        user.save(update_fields=['security_recovery_approver'])
        logger.warning('Operator recovery authority changed user_id=%s organization_id=%s granted=%s', user.pk, user.organization_id, grant)
        self.stdout.write(self.style.SUCCESS(f'Recovery approval authority {"granted" if grant else "revoked"} for user {user.pk}.'))
