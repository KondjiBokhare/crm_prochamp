"""Initial enrollment only, from a trusted private interactive operator console."""
import sys
from getpass import getpass

import pyotp
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.crypto import constant_time_compare

from accounts.mfa_service import cipher
from accounts.models import AuthSession, TotpDevice, User
from accounts.platform_admin import is_platform_identity


class Command(BaseCommand):
    help = 'Enroll an eligible platform administrator or security officer once. No reset or bypass.'

    account_label = 'Platform account'

    @staticmethod
    def eligible(user, role):
        return is_platform_identity(user, role)

    def add_arguments(self, parser):
        parser.add_argument('--email', required=True)

    def handle(self, *args, **options):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError('Use a private interactive terminal; do not redirect or record output.')
        user = User.objects.filter(email__iexact=options['email'].strip()).first()
        if not user or not self.eligible(user, user.role) or TotpDevice.objects.filter(user=user).exists():
            raise CommandError('Account is ineligible or already enrolled. No reset is available here.')
        if not user.check_password(getpass(f'{self.account_label} password: ')):
            raise CommandError('Invalid password.')
        try:
            box = cipher()
        except ValueError as exc:
            raise CommandError('Configure a valid MFA encryption key first.') from exc
        secret = pyotp.random_base32()
        self.stdout.write('PRIVATE: add a time-based account to your authenticator with this setup key:')
        self.stdout.write(secret)
        self.stdout.write('Do not save terminal output or share this key. Clear the terminal after setup.')
        code = getpass('Current six-digit authenticator code: ')
        now = timezone.now()
        totp = pyotp.TOTP(secret)
        counter = int(now.timestamp()) // totp.interval
        valid = next((step for step in (counter, counter - 1, counter + 1)
                      if constant_time_compare(totp.generate_otp(step), code)), None)
        if valid is None:
            raise CommandError('Incorrect code; no device was saved. Remove that authenticator entry and retry.')
        with transaction.atomic():
            actor = User.objects.select_for_update().get(pk=user.pk)
            if not self.eligible(actor, user.role) or actor.password != user.password or TotpDevice.objects.filter(user=actor).exists():
                raise CommandError('Account changed; enrollment cancelled.')
            TotpDevice.objects.create(user=actor, encrypted_secret=box.encrypt(secret.encode()).decode(),
                                      confirmed_at=now, last_counter=valid)
            AuthSession.objects.filter(user=actor, revoked_at__isnull=True).update(revoked_at=now)
        self.stdout.write(self.style.SUCCESS('Authenticator enrolled. Use a fresh code to sign in.'))
