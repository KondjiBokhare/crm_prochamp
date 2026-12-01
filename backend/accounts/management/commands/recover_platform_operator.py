"""Explicit containment and recovery from a private trusted interactive console."""
import sys
from getpass import getpass

import pyotp
from cryptography.fernet import InvalidToken
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts.mfa_service import cipher, password_digest
from accounts.models import PlatformOperatorRecovery, User
from accounts.platform_operator_recovery import (RecoveryError, complete, contain, eligible,
                                                  opposite, validate_new_password)


class Command(BaseCommand):
    help = 'Contain or recover a platform operator from a private trusted console. Never accepts credentials as flags.'

    def add_arguments(self, parser):
        parser.add_argument('action', choices=['contain', 'recover'])
        parser.add_argument('--email', required=True)
        parser.add_argument('--reviewer-email')

    def handle(self, *args, **options):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError('Use a private interactive console. Do not record or redirect output.')
        target = User.objects.filter(email__iexact=options['email'].strip()).first()
        if not eligible(target):
            raise CommandError('Only active non-root platform operators are eligible.')
        try:
            if options['action'] == 'contain':
                reason = input('Containment reason (no credentials): ')
                if input('Type LOCK to contain this account: ') != 'LOCK':
                    raise RecoveryError('Cancelled.')
                item = contain(target.pk, reason)
                self.stdout.write(self.style.SUCCESS(f'Account contained. Recovery incident #{item.pk}. Sessions revoked.'))
                return
            item = PlatformOperatorRecovery.objects.filter(target=target, recovered_at__isnull=True).first()
            reviewer = User.objects.filter(email__iexact=(options.get('reviewer_email') or '').strip()).first()
            from accounts.platform_admin import is_platform_identity
            if (not item or target.security_locked_at != item.locked_at or not reviewer
                    or reviewer.pk == target.pk or not is_platform_identity(reviewer, opposite(target.role))):
                raise RecoveryError('Open containment and an independent active opposite-role reviewer required.')
            self.stdout.write('Verify both identities in person. Investigate previous platform actions before restoring access.')
            self.stdout.write('The recovered operator and independent reviewer must enter their own secrets privately.')
            review_note = input('Independent investigation and restoration justification (no credentials): ')
            if input('Type RECOVER to proceed with rotation and unlock: ') != 'RECOVER':
                raise RecoveryError('Cancelled.')
            new_password = getpass('Recovered operator: new password: ')
            if new_password != getpass('Confirm new password: '):
                raise RecoveryError('Passwords do not match.')
            validate_new_password(target, new_password)
            cipher()  # Verify encryption configuration before displaying a seed.
            expected_digest = password_digest(target)
            started = timezone.now()
            secret = pyotp.random_base32()
            self.stdout.write('PRIVATE: recovered operator only — add a new time-based authenticator entry using this setup key:')
            self.stdout.write(secret)
            self.stdout.write('Never copy the key into logs, screenshots or chat. Setup expires in five minutes.')
            new_otp = getpass('Recovered operator: new authenticator code: ')
            reviewer_password = getpass('Independent reviewer: own password: ')
            reviewer_otp = getpass('Independent reviewer: own fresh authenticator code: ')
            item = complete(item.pk, reviewer.pk, reviewer_password, reviewer_otp,
                            new_password, secret, new_otp, review_note, expected_digest, started)
            self.stdout.write(self.style.SUCCESS(f'Recovery #{item.pk} completed. Old sessions revoked. Fresh login required.'))
        except (RecoveryError, ValueError, InvalidToken) as exc:
            # Crypto errors must not expose secret values in console output.
            raise CommandError(str(exc) if isinstance(exc, RecoveryError) else 'Credential setup unavailable; account remains locked.') from None
