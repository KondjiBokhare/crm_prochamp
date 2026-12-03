"""Private infrastructure-only emergency recovery. Never accept secrets as flags."""
import sys
from getpass import getpass

import pyotp
from cryptography.fernet import InvalidToken
from django.core.management.base import BaseCommand, CommandError
from django.db import IntegrityError
from django.utils import timezone

from accounts.admin_sites import root_identity
from accounts.break_glass import check_codes, complete_break_glass, configured_digests, verify_incident
from accounts.mfa_service import cipher, password_digest
from accounts.models import PlatformOperatorRecovery, User
from accounts.platform_operator_recovery import RecoveryError, eligible, new_authenticator_counter, ROLES, validate_new_password


class Command(BaseCommand):
    help = 'Exceptional private console recovery of one contained platform operator. Requires root MFA and two offline one-time codes.'

    def add_arguments(self, parser):
        parser.add_argument('--email', required=True)
        parser.add_argument('--root-email', required=True)

    def handle(self, *args, **options):
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise CommandError('Private interactive console required; never record or redirect output.')
        try:
            configured_digests()
            target = User.objects.filter(email__iexact=options['email'].strip()).first()
            root = User.objects.filter(email__iexact=options['root_email'].strip()).first()
            if not eligible(target) or not root or not root_identity(root):
                raise RecoveryError('Eligible platform target and separate active root required.')
            item = PlatformOperatorRecovery.objects.filter(target=target, recovered_at__isnull=True).first()
            if not item:
                raise RecoveryError('Open containment required.')
            digest = password_digest(target)
            verify_incident(item, target, list(User.objects.filter(role__in=ROLES)), digest)
            self.stdout.write('EMERGENCY ONLY: verify identities and investigate both roles. Use separately held offline emergency codes. Root web access stays disabled.')
            reason = input('Emergency incident justification (no secrets): ')
            if input('Type BREAK-GLASS to confirm: ') != 'BREAK-GLASS':
                raise RecoveryError('Cancelled.')
            root_password = getpass('Root custodian: own password: ')
            code_a = getpass('Custodian A: offline emergency code: ')
            code_b = getpass('Custodian B: offline emergency code: ')
            check_codes(code_a, code_b)
            new_password = getpass('Recovered operator: new password: ')
            if new_password != getpass('Confirm new password: '):
                raise RecoveryError('Passwords do not match.')
            validate_new_password(target, new_password)
            cipher()
            secret = pyotp.random_base32()
            started = timezone.now()
            self.stdout.write('PRIVATE: add a new TIME-BASED authenticator entry for the recovered operator. Never share this setup key:')
            self.stdout.write(secret)
            self.stdout.write('Setup expires in five minutes. Prepare the root authenticator before entering codes.')
            for attempt in range(3):
                otp = getpass('Recovered operator: NEW authenticator code: ')
                if new_authenticator_counter(secret, otp, timezone.now()) is not None:
                    break
                if attempt == 2:
                    raise RecoveryError('New authenticator verification failed.')
                self.stdout.write('Code did not match. Check the new entry and device time.')
            root_otp = getpass('Root custodian: fresh ROOT authenticator code: ')
            result = complete_break_glass(item.pk, root.pk, root_password, root_otp, code_a, code_b,
                new_password, secret, otp, reason, digest, started)
            self.stdout.write(self.style.SUCCESS(f'Emergency recovery #{result.pk} completed. Both emergency codes consumed. Fresh login required.'))
            self.stdout.write('Disable emergency mode, retire used offline codes, investigate prior actions and use normal independent recovery for remaining operators.')
        except (RecoveryError, InvalidToken, ValueError, IntegrityError) as exc:
            raise CommandError(str(exc) if isinstance(exc, RecoveryError) else 'Emergency recovery unavailable; no account changes committed.') from None
