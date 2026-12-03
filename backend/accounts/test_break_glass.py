import hashlib
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from django.utils import timezone

from .break_glass import complete_break_glass
from .mfa_service import cipher, password_digest
from .models import AuthSession, BreakGlassCodeUse, PlatformOperatorRecovery, TotpDevice, User
from .platform_operator_recovery import RecoveryError, contain

# Deterministic fixtures only; never use these as real emergency codes.
A, B = '1'*64, '2'*64


@override_settings(PLATFORM_ADMIN_ENABLED=True, ROOT_ADMIN_ENABLED=False, BREAK_GLASS_ENABLED=True,
    BREAK_GLASS_CODE_A_SHA256=hashlib.sha256(A.encode()).hexdigest(),
    BREAK_GLASS_CODE_B_SHA256=hashlib.sha256(B.encode()).hexdigest())
class BreakGlassTests(TestCase):
    password = 'Test-Only-Original-Password!83'
    replacement = 'Different-Operator-Password!9472'

    def setUp(self):
        self.root = User.objects.create_superuser('root@example.com', self.password)
        self.admin = User.objects.create_user('admin@example.com', self.password, role=User.Role.PLATFORM_ADMIN, is_staff=True)
        self.officer = User.objects.create_user('officer@example.com', self.password, role=User.Role.PLATFORM_SECURITY_OFFICER, is_staff=True)
        self.root_seed, self.new_seed = pyotp.random_base32(), pyotp.random_base32()
        TotpDevice.objects.create(user=self.root, encrypted_secret=cipher().encrypt(self.root_seed.encode()).decode(), confirmed_at=timezone.now())
        self.item = contain(self.admin.pk, 'Admin unavailable')
        self.peer_item = contain(self.officer.pk, 'Officer unavailable')

    def recover(self, item=None, **overrides):
        item = item or self.item
        item.target.refresh_from_db()
        now = timezone.now()
        data = dict(recovery_id=item.pk, root_id=self.root.pk, root_password=self.password,
            root_otp=pyotp.TOTP(self.root_seed).at(now), code_a=A, code_b=B,
            new_password=self.replacement, new_secret=self.new_seed, new_otp=pyotp.TOTP(self.new_seed).at(now),
            reason='Independent emergency incident reviewed', expected_digest=password_digest(item.target), setup_started=now)
        data.update(overrides)
        return complete_break_glass(**data)

    def assert_locked(self):
        self.admin.refresh_from_db()
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertTrue(self.admin.check_password(self.password))
        self.assertFalse(BreakGlassCodeUse.objects.exists())

    def test_recover_one_operator_with_web_root_disabled(self):
        result = self.recover()
        self.admin.refresh_from_db(); self.officer.refresh_from_db()
        self.assertTrue(self.admin.check_password(self.replacement))
        self.assertIsNone(self.admin.security_locked_at)
        self.assertIsNotNone(self.officer.security_locked_at)
        self.assertEqual(result.reviewer_id, self.root.pk)
        self.assertTrue(result.review_note.startswith('BREAK-GLASS:'))
        self.assertEqual(BreakGlassCodeUse.objects.filter(recovery=result).count(), 2)
        self.assertFalse(AuthSession.objects.filter(revoked_at__isnull=True).exists())
        self.assertEqual(self.client.get('/admin/').status_code, 404)

    def test_disabled_or_bad_configuration_rejected(self):
        with self.settings(BREAK_GLASS_ENABLED=False), self.assertRaises(RecoveryError): self.recover()
        with self.settings(BREAK_GLASS_CODE_B_SHA256=''), self.assertRaises(RecoveryError): self.recover()
        self.assert_locked()

    def test_both_codes_required_and_distinct(self):
        for overrides in [dict(code_a=''), dict(code_b='3'*64), dict(code_a=B, code_b=A)]:
            with self.assertRaises(RecoveryError): self.recover(**overrides)
        self.assert_locked()

    def test_healthy_opposite_operator_blocks_emergency(self):
        User.objects.create_user('healthy@example.com', self.password, role=User.Role.PLATFORM_SECURITY_OFFICER, is_staff=True)
        with self.assertRaises(RecoveryError): self.recover()
        self.assert_locked()

    def test_root_password_otp_and_role_required(self):
        for overrides in [dict(root_password='wrong'), dict(root_otp='wrong'), dict(root_id=self.officer.pk)]:
            with self.assertRaises(RecoveryError): self.recover(**overrides)
        self.assertEqual(TotpDevice.objects.get(user=self.root).failure_count, 1)
        self.assert_locked()

    def test_stale_setup_and_password_reuse_denied(self):
        for overrides in [dict(setup_started=timezone.now()-timedelta(minutes=6)), dict(new_password=self.password), dict(new_otp='bad'), dict(expected_digest='stale')]:
            with self.assertRaises(RecoveryError): self.recover(**overrides)
        self.assert_locked()

    def test_consumed_codes_cannot_be_reused(self):
        self.recover()
        another = contain(self.admin.pk, 'Second incident')
        # All opposite-role operators are locked again, but used codes remain invalid.
        with self.assertRaisesMessage(RecoveryError, 'already consumed'): self.recover(self.peer_item)
        another.refresh_from_db()
        self.assertIsNone(another.recovered_at)
        self.assertEqual(BreakGlassCodeUse.objects.count(), 2)

    def test_audit_failure_rolls_back_credentials_and_codes(self):
        with patch.object(PlatformOperatorRecovery, 'save', side_effect=RuntimeError('audit failure')):
            with self.assertRaises(RuntimeError): self.recover()
        self.assert_locked()
        self.assertFalse(AuthSession.objects.exists())

    def test_noninteractive_command_denied(self):
        with patch('accounts.management.commands.break_glass_recover.sys.stdin.isatty', return_value=False):
            with self.assertRaises(CommandError):
                call_command('break_glass_recover', email=self.admin.email, root_email=self.root.email)
        self.assert_locked()
