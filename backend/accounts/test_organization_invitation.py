import pyotp
from .mfa_service import cipher
from .models import TotpDevice
from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.core.exceptions import ValidationError
from django.test import TestCase, override_settings, Client
from django.urls import reverse
from django.utils import timezone
from django.contrib.admin.models import LogEntry

from .models import Organization, OrganizationAdminInvitation, User
from .organization_invitation import issue_invitation, accept_invitation, digest_code


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False, PLATFORM_LOGIN_LIMIT_ENABLED=False, EMAIL_PROVIDER='smtp',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   ORGANIZATION_INVITATION_URL='https://example.com/organization-admin/activate/')
class OrganizationInvitationTests(TestCase):
    password = 'Strong-Test-Password!8274'

    def setUp(self):
        self.org = Organization.objects.create(name='Tenant A')
        self.platform = User.objects.create_user('platform@example.com', self.password,
                                                role=User.Role.PLATFORM_ADMIN, is_staff=True)
        self.url = reverse('platform_admin:accounts_organizationadmininvitation_add')
        self.activation = reverse('organization-admin-activate')

    def platform_login(self):
        secret = pyotp.random_base32()
        TotpDevice.objects.create(user=self.platform, encrypted_secret=cipher().encrypt(secret.encode()).decode(), confirmed_at=timezone.now())
        response = self.client.post(reverse('platform_admin:login'), {'username': self.platform.email, 'password': self.password, 'otp': pyotp.TOTP(secret).now()})
        self.assertEqual(response.status_code, 302)

    def issue(self):
        return issue_invitation(organization=self.org, email='tenant-admin@example.com', actor=self.platform)

    def test_send_email_and_accept_once(self):
        self.platform_login()
        response = self.client.post(self.url, {'organization': self.org.pk, 'email': 'tenant-admin@example.com'})
        self.assertEqual(response.status_code, 302)
        invitation = OrganizationAdminInvitation.objects.get()
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['tenant-admin@example.com'])
        code = mail.outbox[0].body.split('Enter this one-time activation code:\n')[1].splitlines()[0]
        self.assertEqual(invitation.token_digest, digest_code(code))
        self.assertNotEqual(invitation.token_digest, code)
        self.assertFalse(User.objects.filter(email=invitation.email).exists())
        self.assertTrue(LogEntry.objects.filter(user=self.platform, object_id=str(invitation.pk)).exists())
        self.client.logout()
        payload = {'code': code, 'password': self.password, 'confirm_password': self.password, 'is_superuser': True, 'organization': 999}
        response = self.client.post(self.activation, payload)
        self.assertRedirects(response, reverse('organization-admin-activated'))
        user = User.objects.get(email=invitation.email)
        self.assertTrue(user.check_password(self.password))
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)
        self.assertEqual(user.role, User.Role.ADMIN)
        self.assertEqual(user.organization_id, self.org.pk)
        self.assertEqual(user.crm_permissions, ['userManagement'])
        invitation.refresh_from_db()
        self.assertEqual(invitation.accepted_user, user)
        self.assertIsNotNone(invitation.accepted_at)
        self.assertContains(self.client.post(self.activation, payload), 'invalid, expired or already used')

    def test_duplicate_pending_and_existing_admin(self):
        self.issue()
        with self.assertRaises(ValidationError):
            self.issue()
        User.objects.create_user('existing@example.com', self.password, role=User.Role.ADMIN, organization=self.org)
        with self.assertRaises(ValidationError):
            self.issue()

    def test_expired_invitation_cannot_activate_and_can_be_replaced(self):
        invitation, code = self.issue()
        invitation.expires_at = timezone.now() - timedelta(seconds=1)
        invitation.save(update_fields=['expires_at'])
        with self.assertRaises(ValidationError):
            accept_invitation(code=code, password=self.password)
        replacement, _ = self.issue()
        invitation.refresh_from_db()
        self.assertIsNotNone(invitation.revoked_at)
        self.assertNotEqual(replacement.pk, invitation.pk)

    def test_existing_email_cannot_be_promoted(self):
        invitation, code = self.issue()
        User.objects.create_user(invitation.email, self.password, role=User.Role.CUSTOMER)
        with self.assertRaises(ValidationError):
            accept_invitation(code=code, password=self.password)
        self.assertEqual(User.objects.get(email=invitation.email).role, User.Role.CUSTOMER)

    def test_unauthorized_invitation_and_csrf(self):
        other = User.objects.create_user('org-admin@example.com', self.password, role=User.Role.ADMIN, organization=self.org)
        with self.assertRaises(ValidationError):
            issue_invitation(organization=self.org, email='new@example.com', actor=other)
        self.client.force_login(other)
        self.assertEqual(self.client.post(self.url, {'organization': self.org.pk, 'email': 'new@example.com'}).status_code, 302)
        self.assertFalse(OrganizationAdminInvitation.objects.exists())
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.activation, {'code': 'bad'}).status_code, 403)

    def test_mail_failure_revokes_invitation(self):
        self.platform_login()
        with patch('accounts.organization_invitation.deliver_invitation', side_effect=RuntimeError('mail failure')):
            self.assertEqual(self.client.post(self.url, {'organization': self.org.pk, 'email': 'tenant-admin@example.com'}).status_code, 302)
        self.assertIsNotNone(OrganizationAdminInvitation.objects.get().revoked_at)
        self.assertFalse(User.objects.filter(email='tenant-admin@example.com').exists())

    def test_invalid_password_and_code(self):
        invitation, code = self.issue()
        self.assertContains(self.client.post(self.activation, {'code': code, 'password': 'short', 'confirm_password': 'short'}), 'Ensure this value has at least 14 characters')
        with self.assertRaises(ValidationError):
            accept_invitation(code='invalid', password=self.password)
        invitation.refresh_from_db()
        self.assertIsNone(invitation.accepted_at)

    @override_settings(PLATFORM_ADMIN_ENABLED=False)
    def test_activation_disabled(self):
        self.assertEqual(self.client.get(self.activation).status_code, 404)
