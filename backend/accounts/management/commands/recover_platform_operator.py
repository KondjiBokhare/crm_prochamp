"""Explicit containment and recovery from a private trusted interactive console."""
import sys
from datetime import timedelta
from getpass import getpass

import pyotp
from cryptography.fernet import InvalidToken
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from accounts.mfa_service import cipher, password_digest
from accounts.models import PlatformOperatorRecovery, TotpDevice, User
from accounts.platform_operator_recovery import (RecoveryError, complete, contain, eligible,
                                                  new_authenticator_counter, opposite, validate_new_password)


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
            if not TotpDevice.objects.filter(user=reviewer, confirmed_at__isnull=False).exists():
                raise RecoveryError('The reviewer has no confirmed authenticator. Contact trusted security operations; no bypass is available.')
            self.stdout.write('RECOVERY CHECKLIST (private console only)')
            self.stdout.write(f'Account to recover: {target.email} ({target.role})')
            self.stdout.write(f'Independent reviewer: {reviewer.email} ({reviewer.role})')
            self.stdout.write('Before continuing: both people must be present, know their passwords, and the reviewer must have access to their existing authenticator.')
            self.stdout.write('If the reviewer lost their authenticator, stop. Restore it from a trusted backup or contact security operations. Do not remove the database device or bypass MFA.')
            self.stdout.write('Verify both identities in person. Investigate previous platform actions before restoring access.')
            self.stdout.write('The recovered operator and independent reviewer must enter their own secrets privately.')
            review_note = input('Independent investigation and restoration justification (no credentials): ')
            if input('Type RECOVER to proceed with rotation and unlock: ') != 'RECOVER':
                raise RecoveryError('Cancelled.')
            self.stdout.write('STEP 1/4 — Recovered operator: choose a different password (14–128 characters). Input is hidden.')
            new_password = getpass('Recovered operator: new password: ')
            if new_password != getpass('Confirm new password: '):
                raise RecoveryError('Passwords do not match.')
            validate_new_password(target, new_password)
            self.stdout.write('STEP 2/4 — Independent reviewer: enter your OWN existing password. Keep your existing authenticator ready.')
            reviewer_password = getpass('Independent reviewer: own password: ')
            cipher()  # Verify encryption configuration before displaying a seed.
            expected_digest = password_digest(target)
            started = timezone.now()
            secret = pyotp.random_base32()
            self.stdout.write('STEP 3/4 — Recovered operator: open your authenticator, select Add account / Enter setup key, name it TechGear recovered operator, select Time based, and enter the NEW key below.')
            self.stdout.write('PRIVATE: recovered operator only — add a new time-based authenticator entry using this setup key:')
            self.stdout.write(secret)
            self.stdout.write('Never copy the key into logs, screenshots or chat. Setup expires in five minutes.')
            self.stdout.write('STEP 4/4 — Verify the NEW authenticator first. Use the entry just created for the recovered account, not the reviewer entry or a previous failed setup.')
            for attempt in range(3):
                new_otp = getpass('Recovered operator: new authenticator code: ')
                now = timezone.now()
                if not started <= now < started + timedelta(minutes=5):
                    raise RecoveryError('Authenticator setup expired; start again.')
                if new_authenticator_counter(secret, new_otp, now) is not None:
                    self.stdout.write('New authenticator code verified locally. Account is STILL locked until independent approval succeeds.')
                    break
                if attempt == 2:
                    raise RecoveryError('Incorrect new authenticator code after three attempts; start again.')
                self.stdout.write('Code did not match. Check the new setup key, Time based mode and automatic phone/computer time. Wait for a fresh code. Same setup remains valid within five minutes.')
            self.stdout.write('Independent reviewer: use your EXISTING authenticator entry and enter a fresh code promptly. Both codes will be checked again before any account change.')
            reviewer_otp = getpass('Independent reviewer: own fresh authenticator code: ')
            item = complete(item.pk, reviewer.pk, reviewer_password, reviewer_otp,
                            new_password, secret, new_otp, review_note, expected_digest, started)
            self.stdout.write(self.style.SUCCESS(f'Recovery #{item.pk} completed. Old sessions revoked. Fresh login required.'))
            self.stdout.write('Wait for the next authenticator code before sign-in. Use the new password and NEW authenticator on your own platform login page. Remove obsolete setup entries privately.')
        except (RecoveryError, ValueError, InvalidToken) as exc:
            # Crypto errors must not expose secret values in console output.
            if options['action'] == 'recover':
                self.stderr.write('Recovery did not complete. Do not use a setup key from this failed attempt; start again only when both operators are ready. Contact trusted security operations if either authenticator is unavailable.')
            raise CommandError(str(exc) if isinstance(exc, RecoveryError) else 'Credential setup unavailable; account remains locked.') from None
