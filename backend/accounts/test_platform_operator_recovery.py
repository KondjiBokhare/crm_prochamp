from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.core.management import call_command, CommandError
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .mfa_service import cipher, password_digest
from .models import (AuthSession, MfaRecoveryCode, Organization, OrganizationAdminInvitation,
                     PlatformOperatorRecovery, PrivilegedAccountIncident, PrivilegedCredentialRecovery,
                     TemporaryAdminGrant, TotpDevice, User)
from .platform_mfa import SESSION_KEY
from .platform_operator_recovery import RecoveryError, complete, contain


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False, PLATFORM_LOGIN_LIMIT_ENABLED=False)
class PlatformOperatorRecoveryTests(TestCase):
    password = 'Test-Only-Operator-Password!8321'
    replacement = 'New-Private-Operator-Password!9472'

    def setUp(self):
        self.admin = User.objects.create_user('platform@example.com', self.password, role=User.Role.PLATFORM_ADMIN, is_staff=True)
        self.officer = User.objects.create_user('officer@example.com', self.password, role=User.Role.PLATFORM_SECURITY_OFFICER, is_staff=True)
        self.seeds = {}
        for user in (self.admin, self.officer):
            self.seeds[user.pk] = pyotp.random_base32()
            TotpDevice.objects.create(user=user, encrypted_secret=cipher().encrypt(self.seeds[user.pk].encode()).decode(), confirmed_at=timezone.now())
        self.new_seed = pyotp.random_base32()

    def recover(self, item, reviewer=None, **overrides):
        reviewer = reviewer or self.officer
        item.target.refresh_from_db()
        data = dict(recovery_id=item.pk, reviewer_id=reviewer.pk, reviewer_password=self.password,
                    reviewer_otp=pyotp.TOTP(self.seeds[reviewer.pk]).now(), new_password=self.replacement,
                    new_secret=self.new_seed, new_otp=pyotp.TOTP(self.new_seed).now(),
                    review_note='Independent identity and incident review completed.',
                    expected_digest=password_digest(item.target), setup_started=timezone.now())
        data.update(overrides)
        return complete(**data)

    def test_containment_revokes_session_and_invitation_and_blocks_panel(self):
        self.assertEqual(self.client.post(reverse('platform_admin:login'), {'username':self.admin.email, 'password':self.password, 'otp':pyotp.TOTP(self.seeds[self.admin.pk]).now()}).status_code, 302)
        sid = self.client.session[SESSION_KEY]
        org = Organization.objects.create(name='Recovery test tenant')
        invite = OrganizationAdminInvitation.objects.create(organization=org, email='tenant@example.com', token_digest='a'*64, created_by=self.admin, expires_at=timezone.now()+timedelta(hours=1))
        item = contain(self.admin.pk, 'Suspected account compromise')
        self.admin.refresh_from_db(); invite.refresh_from_db()
        self.assertEqual(self.admin.security_locked_at, item.locked_at)
        self.assertIsNotNone(AuthSession.objects.get(pk=sid).revoked_at)
        self.assertIsNotNone(invite.revoked_at)
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 302)
        self.assertEqual(item.containment_summary['invitations'], 1)

    def test_independent_rotation_revokes_old_codes_and_requires_new_login(self):
        old = TotpDevice.objects.get(user=self.admin)
        MfaRecoveryCode.objects.create(device=old, code_digest='b'*64)
        item = contain(self.admin.pk, 'Compromised credentials')
        result = self.recover(item)
        self.admin.refresh_from_db()
        self.assertIsNone(self.admin.security_locked_at)
        self.assertFalse(self.admin.check_password(self.password))
        self.assertTrue(self.admin.check_password(self.replacement))
        self.assertEqual(result.reviewer_id, self.officer.pk)
        self.assertFalse(MfaRecoveryCode.objects.filter(device_id=old.pk).exists())
        device = TotpDevice.objects.get(user=self.admin)
        self.assertEqual(cipher().decrypt(device.encrypted_secret.encode()).decode(), self.new_seed)
        self.assertGreaterEqual(device.last_counter, 0)
        self.assertFalse(AuthSession.objects.filter(user__in=[self.admin,self.officer],revoked_at__isnull=True).exists())
        self.assertEqual(self.client.get(reverse('platform_admin:index')).status_code, 302)
        login_url = reverse('platform_admin:login')
        # The setup OTP was consumed; use a later counter in a simulated next interval.
        later = timezone.now()+timedelta(seconds=60)
        with patch('accounts.platform_mfa.timezone.now', return_value=later):
            code = pyotp.TOTP(self.new_seed).at(later)
            self.assertEqual(self.client.post(login_url, {'username':self.admin.email, 'password':self.password, 'otp':code}).status_code, 200)
            self.assertEqual(self.client.post(login_url, {'username':self.admin.email, 'password':self.replacement, 'otp':code}).status_code, 302)
        with self.assertRaises(RecoveryError):
            self.recover(item)

    def test_security_officer_can_be_recovered_by_platform_admin(self):
        item = contain(self.officer.pk, 'Lost authenticator')
        self.assertEqual(self.recover(item, reviewer=self.admin).reviewer_id, self.admin.pk)
        self.officer.refresh_from_db()
        self.assertEqual(self.officer.role, User.Role.PLATFORM_SECURITY_OFFICER)
        self.assertIsNone(self.officer.security_locked_at)

    def test_reject_self_same_role_and_locked_reviewer(self):
        item = contain(self.admin.pk, 'Incident')
        with self.assertRaises(RecoveryError): self.recover(item, reviewer=self.admin)
        other = User.objects.create_user('other@example.com', self.password, role=User.Role.PLATFORM_ADMIN, is_staff=True)
        with self.assertRaises(RecoveryError): self.recover(item, reviewer_id=other.pk)
        contain(self.officer.pk, 'Second incident')
        with self.assertRaises(RecoveryError): self.recover(item)
        self.admin.refresh_from_db()
        self.assertIsNotNone(self.admin.security_locked_at)

    def test_invalid_password_otp_and_stale_setup_do_not_unlock(self):
        item = contain(self.admin.pk, 'Incident')
        for overrides in [dict(reviewer_password='wrong'), dict(new_otp='bad'), dict(new_password=self.password), dict(setup_started=timezone.now()-timedelta(minutes=6)), dict(expected_digest='stale')]:
            with self.assertRaises(RecoveryError): self.recover(item, **overrides)
        with self.assertRaises(RecoveryError): self.recover(item, reviewer_otp='invalid')
        self.assertEqual(TotpDevice.objects.get(user=self.officer).failure_count, 1)
        self.admin.refresh_from_db()
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertTrue(self.admin.check_password(self.password))

    def test_duplicate_containment_and_root_or_tenant_denied(self):
        contain(self.admin.pk, 'Incident')
        with self.assertRaises(RecoveryError): contain(self.admin.pk, 'Duplicate')
        root = User.objects.create_superuser('root@example.com', self.password)
        tenant = User.objects.create_user('tenant@example.com', self.password, role=User.Role.ADMIN)
        for user in (root, tenant):
            with self.assertRaises(RecoveryError): contain(user.pk, 'Invalid target')
        self.assertEqual(PlatformOperatorRecovery.objects.count(), 1)

    def test_audit_failure_reverts_rotation_and_preserves_lock(self):
        item = contain(self.admin.pk, 'Incident')
        with patch.object(PlatformOperatorRecovery, 'save', side_effect=RuntimeError('audit failure')):
            with self.assertRaises(RuntimeError): self.recover(item)
        self.admin.refresh_from_db(); item.refresh_from_db()
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertTrue(self.admin.check_password(self.password))
        self.assertIsNone(item.recovered_at)
        self.assertEqual(TotpDevice.objects.get(user=self.officer).last_counter, -1)

    def test_noninteractive_command_rejected(self):
        with patch('accounts.management.commands.recover_platform_operator.sys.stdin.isatty', return_value=False):
            with self.assertRaises(CommandError):
                call_command('recover_platform_operator', 'contain', email=self.admin.email)
        self.assertFalse(PlatformOperatorRecovery.objects.exists())

    def test_open_recovery_and_delegation_authorizations_retired(self):
        org = Organization.objects.create(name='Incident tenant')
        tenant = User.objects.create_user('tenant-admin@example.com', self.password, role=User.Role.ADMIN, organization=org, security_locked_at=timezone.now())
        delegate = User.objects.create_user('delegate@example.com', self.password, role=User.Role.MANAGEMENT, organization=org)
        incident = PrivilegedAccountIncident.objects.create(user=tenant, organization=org, locked_by=self.admin, reason='Test incident', status='REVIEW_CONFIRMED')
        recovery = PrivilegedCredentialRecovery.objects.create(incident=incident, requested_by=self.admin, decided_by=self.officer, request_note='Test', account_digest='a'*64, locked_at=tenant.security_locked_at, status='AUTHORIZED', token_digest='b'*64, encrypted_secret='placeholder', expires_at=timezone.now()+timedelta(minutes=15))
        grant = TemporaryAdminGrant.objects.create(organization=org, incident=incident, delegate=delegate, requested_by=self.admin, decided_by=self.officer, request_note='Test', account_digest='c'*64, status='ACTIVE', expires_at=timezone.now()+timedelta(hours=4))
        item = contain(self.officer.pk, 'Compromised reviewer')
        recovery.refresh_from_db(); grant.refresh_from_db()
        self.assertEqual(recovery.status, 'EXPIRED')
        self.assertEqual(recovery.token_digest, '')
        self.assertEqual(recovery.encrypted_secret, '')
        self.assertEqual(grant.status, 'EXPIRED')
        self.recover(item, reviewer=self.admin)
        grant.refresh_from_db(); recovery.refresh_from_db()
        self.assertEqual(grant.status, 'EXPIRED')
        self.assertEqual(recovery.status, 'EXPIRED')

    def test_both_login_pages_explain_recovery_without_public_reset(self):
        for panel in ('platform_admin', 'platform_security'):
            response = self.client.get(reverse(f'{panel}:login'))
            self.assertContains(response, 'Sign-in and account recovery guide')
            self.assertContains(response, 'Lost authenticator, forgotten password or locked account?')
            self.assertContains(response, 'No public reset or MFA bypass is available.')
            self.assertContains(response, 'opposite platform role')
            self.assertNotIn('_auth_user_id', self.client.session)

    def test_console_asks_passwords_before_setup_and_requires_both_codes(self):
        from io import StringIO
        item = contain(self.admin.pk, 'Test guided recovery')
        module = 'accounts.management.commands.recover_platform_operator'
        reviewer_code = pyotp.TOTP(self.seeds[self.officer.pk]).now()
        new_code = pyotp.TOTP(self.new_seed).now()
        with patch(f'{module}.sys.stdin.isatty', return_value=True), \
             patch(f'{module}.sys.stdout.isatty', return_value=True), \
             patch('builtins.input', side_effect=['Independent verification', 'RECOVER']), \
             patch(f'{module}.pyotp.random_base32', return_value=self.new_seed), \
             patch(f'{module}.getpass', side_effect=[self.replacement, self.replacement, self.password, new_code, reviewer_code]) as prompts:
            output = StringIO()
            call_command('recover_platform_operator', 'recover', email=self.admin.email,
                         reviewer_email=self.officer.email, stdout=output)
        self.assertEqual([call.args[0] for call in prompts.call_args_list], [
            'Recovered operator: new password: ', 'Confirm new password: ',
            'Independent reviewer: own password: ', 'Recovered operator: new authenticator code: ',
            'Independent reviewer: own fresh authenticator code: '])
        self.assertIn('STEP 4/4', output.getvalue())
        item.refresh_from_db()
        self.assertIsNotNone(item.recovered_at)

    def test_console_retries_new_code_before_reviewer_otp(self):
        from io import StringIO
        item = contain(self.admin.pk, 'Test setup retry')
        module = 'accounts.management.commands.recover_platform_operator'
        with patch(f'{module}.sys.stdin.isatty', return_value=True), \
             patch(f'{module}.sys.stdout.isatty', return_value=True), \
             patch('builtins.input', side_effect=['Independent verification', 'RECOVER']), \
             patch(f'{module}.pyotp.random_base32', return_value=self.new_seed), \
             patch(f'{module}.getpass', side_effect=[self.replacement, self.replacement, self.password, 'bad', pyotp.TOTP(self.new_seed).now(), pyotp.TOTP(self.seeds[self.officer.pk]).now()]):
            output = StringIO()
            call_command('recover_platform_operator', 'recover', email=self.admin.email,
                         reviewer_email=self.officer.email, stdout=output)
        self.assertIn('Code did not match', output.getvalue())
        self.assertIn('Account is STILL locked', output.getvalue())
        item.refresh_from_db()
        self.assertIsNotNone(item.recovered_at)

    def test_console_three_bad_new_codes_preserve_lock_and_reviewer_counter(self):
        from io import StringIO
        item = contain(self.admin.pk, 'Test exhausted setup retry')
        module = 'accounts.management.commands.recover_platform_operator'
        with patch(f'{module}.sys.stdin.isatty', return_value=True), \
             patch(f'{module}.sys.stdout.isatty', return_value=True), \
             patch('builtins.input', side_effect=['Independent verification', 'RECOVER']), \
             patch(f'{module}.pyotp.random_base32', return_value=self.new_seed), \
             patch(f'{module}.getpass', side_effect=[self.replacement, self.replacement, self.password, 'bad', 'bad', 'bad']) as prompts:
            with self.assertRaisesMessage(CommandError, 'after three attempts'):
                call_command('recover_platform_operator', 'recover', email=self.admin.email,
                             reviewer_email=self.officer.email, stdout=StringIO(), stderr=StringIO())
        self.assertEqual(prompts.call_count, 6)
        item.refresh_from_db(); self.admin.refresh_from_db()
        self.assertIsNone(item.recovered_at)
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertTrue(self.admin.check_password(self.password))
        self.assertEqual(TotpDevice.objects.get(user=self.officer).last_counter, -1)
