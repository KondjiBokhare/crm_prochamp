import secrets
from datetime import timedelta
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from django.utils import timezone
import pyotp
from rest_framework.test import APITestCase
from .mfa_service import cipher, digest, password_digest
from .models import AccountRecoveryRequest as Recovery, AuthSession, Organization, TotpDevice, User
from .views import issue_session_tokens


@override_settings(ACTION_STEP_UP_REQUIRED=False, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True)
class RecoveryAuthorizationTests(APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Tenant A')
        self.other_org = Organization.objects.create(name='Tenant B')
        self.secrets = {}
        self.admin = self.employee('admin@example.com', 'ADMIN', permissions=['userManagement'])
        self.approver = self.employee('approver@example.com', 'MANAGEMENT', grant=True)
        self.target = self.employee('target@example.com', 'OPERATIONS')
        self.ordinary = self.employee('ordinary@example.com', 'MANAGEMENT')
        self.other = self.employee('other@example.com', 'ADMIN', org=self.other_org, permissions=['userManagement'])
        self.item = self.create_request(self.target)
        self.queue = '/api/auth/recovery-requests/'

    def employee(self, email, role, *, org=None, permissions=None, grant=False):
        user = User.objects.create_user(email=email, role=role, organization=org or self.org,
            crm_permissions=permissions or [], security_recovery_approver=grant)
        secret = pyotp.random_base32()
        self.secrets[user.pk] = secret
        TotpDevice.objects.create(user=user, encrypted_secret=cipher().encrypt(secret.encode()).decode(), confirmed_at=timezone.now())
        return user

    def create_request(self, target, status='PENDING_REVIEW'):
        return Recovery.objects.create(user=target, organization=target.organization, method='ASSISTED', status=status,
            token_digest=digest(secrets.token_urlsafe(32)), email_digest='', password_digest=password_digest(target),
            verified_at=timezone.now(), expires_at=timezone.now()+timedelta(hours=24))

    def login(self, user):
        access, _ = issue_session_tokens(user, mfa_verified=True)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + access)

    def decision(self, user, decision, item=None, *, otp=True, note='Identity verified against independent company records'):
        self.login(user)
        headers = {'HTTP_X_ACTION_OTP': pyotp.TOTP(self.secrets[user.pk]).now()} if otp else {}
        return self.client.post(f'{self.queue}{(item or self.item).pk}/decision/', {'decision':decision, 'note':note}, format='json', **headers)

    def test_sequential_queues_and_approval_do_not_reset_account(self):
        self.login(self.approver)
        self.assertEqual(self.client.get(self.queue).data['requests'], [])
        self.assertEqual(self.decision(self.approver, 'APPROVE').status_code, 404)
        self.login(self.admin)
        self.assertEqual(len(self.client.get(self.queue).data['requests']), 1)
        self.assertEqual(self.decision(self.admin, 'VERIFY').status_code, 200)
        self.login(self.approver)
        rows = self.client.get(self.queue).data['requests']
        self.assertEqual(len(rows), 1)
        self.assertNotIn('token_digest', rows[0])
        self.assertNotIn('password_digest', rows[0])
        old_secret = TotpDevice.objects.get(user=self.target).encrypted_secret
        issue_session_tokens(self.target, mfa_verified=True)
        self.assertEqual(self.decision(self.approver, 'APPROVE').status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'APPROVED')
        self.assertEqual(self.item.reviewed_by, self.admin)
        self.assertEqual(self.item.decided_by, self.approver)
        self.assertEqual(TotpDevice.objects.get(user=self.target).encrypted_secret, old_secret)
        self.assertTrue(AuthSession.objects.filter(user=self.target, revoked_at__isnull=True).exists())
        self.assertNotEqual(self.decision(self.approver, 'APPROVE').status_code, 200)

    def test_review_rejection_never_reaches_approver(self):
        self.assertEqual(self.decision(self.admin, 'REJECT').status_code, 200)
        self.login(self.approver)
        self.assertEqual(self.client.get(self.queue).data['requests'], [])
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'REJECTED')

    def test_final_rejection(self):
        self.assertEqual(self.decision(self.admin, 'VERIFY').status_code, 200)
        self.assertEqual(self.decision(self.approver, 'REJECT').status_code, 200)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'REJECTED')
        self.assertEqual(self.item.decided_by, self.approver)

    def test_cross_tenant_unprivileged_and_admin_target_denied(self):
        self.login(self.other)
        self.assertEqual(self.client.get(self.queue).data['requests'], [])
        self.assertEqual(self.decision(self.other, 'VERIFY').status_code, 404)
        self.login(self.ordinary)
        self.assertEqual(self.client.get(self.queue).status_code, 403)
        self.assertEqual(self.decision(self.ordinary, 'APPROVE').status_code, 403)
        admin_request = self.create_request(self.admin)
        self.assertEqual(self.decision(self.admin, 'VERIFY', admin_request).status_code, 404)
        approver_request = self.create_request(self.approver)
        self.assertEqual(self.decision(self.admin, 'VERIFY', approver_request).status_code, 200)
        self.assertEqual(self.decision(self.approver, 'APPROVE', approver_request).status_code, 404)

    def test_fresh_mfa_required_even_when_general_policy_disabled(self):
        self.assertEqual(self.decision(self.admin, 'VERIFY', otp=False).status_code, 403)
        self.assertEqual(self.decision(self.admin, 'VERIFY', note='').status_code, 400)
        self.item.refresh_from_db()
        self.assertEqual(self.item.status, 'PENDING_REVIEW')

    def test_expired_or_changed_account_not_authorized(self):
        self.item.expires_at = timezone.now()-timedelta(seconds=1)
        self.item.save(update_fields=['expires_at'])
        self.assertEqual(self.decision(self.admin, 'VERIFY').status_code, 404)
        another = self.create_request(self.target)
        self.target.email = 'changed@example.com'
        self.target.save(update_fields=['email'])
        self.assertEqual(self.decision(self.admin, 'VERIFY', another).status_code, 409)

    def test_provisioning_and_revocation(self):
        call_command('set_recovery_approver', email=self.ordinary.email, organization_id=self.org.pk)
        self.login(self.ordinary)
        self.assertEqual(self.client.get(self.queue).status_code, 200)
        call_command('set_recovery_approver', email=self.ordinary.email, organization_id=self.org.pk, revoke=True)
        self.assertEqual(self.client.get(self.queue).status_code, 403)
        with self.assertRaises(CommandError):
            call_command('set_recovery_approver', email=self.admin.email, organization_id=self.org.pk)
        with self.assertRaises(CommandError):
            call_command('set_recovery_approver', email=self.ordinary.email, organization_id=self.other_org.pk)

    def test_review_authority_revocation_blocks_final_approval(self):
        self.assertEqual(self.decision(self.admin, 'VERIFY').status_code, 200)
        self.admin.crm_permissions = []
        self.admin.save(update_fields=['crm_permissions'])
        self.assertEqual(self.decision(self.approver, 'APPROVE').status_code, 409)
