from datetime import timedelta
from unittest.mock import patch

from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import OrganizationSecurityInvitation as Invitation, User
from .mfa_service import mfa_required
from .organization_invitation import digest_code
from . import test_privileged_incidents as fixtures


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True,
                   STAFF_INVITATION_URL='https://api.example.com/staff/activate/',
                   EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class OrganizationSecurityInvitationTests(TestCase):
    password = fixtures.PrivilegedIncidentTests.password
    fresh_code = fixtures.PrivilegedIncidentTests.fresh_code
    recipient = 'tenant-security@example.com'

    def setUp(self):
        fixtures.PrivilegedIncidentTests.setUp(self)
        self.clock = timezone.now()
        clock = patch('django.utils.timezone.now', side_effect=lambda: self.clock)
        clock.start(); self.addCleanup(clock.stop)
        self.make_url = reverse('platform_admin:organization_security_invitation')
        self.review_url = reverse('platform_security:organization_security_invitation')
        self.activate_url = reverse('organization-security-activate')

    def request_invite(self, **changes):
        self.clock += timedelta(seconds=31)
        data = {'organization': self.org.pk, 'name': 'Security Officer', 'email': self.recipient,
                'note': 'Verified independent appointment', 'otp': self.fresh_code(self.platform)}
        return self.platform_client.post(self.make_url, {**data, **changes})

    def review(self, item, **changes):
        self.clock += timedelta(seconds=31)
        data = {'target': item.pk, 'action': 'APPROVE', 'note': 'Independent verification', 'otp': self.fresh_code(self.officer)}
        return self.officer_client.post(self.review_url, {**data, **changes})

    def approved(self):
        self.assertEqual(self.request_invite().status_code, 302)
        item = Invitation.objects.get()
        self.assertEqual(self.review(item).status_code, 302)
        item.refresh_from_db()
        raw = mail.outbox[-1].body.split('Enter this single-use activation code:\n')[1].splitlines()[0]
        self.assertEqual(item.token_digest, digest_code(raw))
        self.assertIn('https://api.example.com/organization-security/activate/', mail.outbox[-1].body)
        return item, raw

    def activate(self, raw):
        return self.client.post(self.activate_url, {'code': raw, 'password': 'New-Officer-Password!4678', 'confirm_password': 'New-Officer-Password!4678'})

    def test_two_party_creation_and_single_use_activation(self):
        item, raw = self.approved()
        self.assertFalse(User.objects.filter(email=self.recipient).exists())
        self.assertEqual(self.activate(raw).status_code, 302)
        user = User.objects.get(email=self.recipient)
        self.assertEqual(user.organization_id, self.org.pk)
        self.assertEqual(user.role, User.Role.MANAGEMENT)
        self.assertTrue(user.security_recovery_approver)
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertEqual(user.crm_permissions, [])
        self.assertEqual(user.approval_authorities, {})
        from .recovery_authorization import recovery_authority
        self.assertEqual(recovery_authority(user), "APPROVER")
        with self.settings(STAFF_TOTP_REQUIRED=False):
            self.assertTrue(mfa_required(user))
        item.refresh_from_db()
        self.assertEqual(item.status, 'ACCEPTED')
        self.assertIsNone(item.token_digest)
        self.assertEqual(self.activate(raw).status_code, 200)
        self.assertEqual(self.request_invite(email='other@example.com').status_code, 409)
        from crm.audit_integrity import verify_audit_chain
        self.assertEqual(verify_audit_chain(self.org.pk)['status'], 'VERIFIED')

    def test_expired_code_and_retry(self):
        item, raw = self.approved()
        Invitation.objects.filter(pk=item.pk).update(expires_at=self.clock-timedelta(seconds=1))
        self.assertEqual(self.activate(raw).status_code, 200)
        self.assertFalse(User.objects.filter(email=self.recipient).exists())
        self.assertEqual(self.request_invite().status_code, 302)
        item.refresh_from_db()
        self.assertEqual(item.status, 'EXPIRED')
        self.assertIsNone(item.token_digest)

    def test_wrong_role_and_duplicate_request(self):
        self.assertEqual(self.request_invite().status_code, 302)
        item = Invitation.objects.get()
        self.assertEqual(self.request_invite().status_code, 409)
        result = self.platform_client.post(self.review_url, {'target': item.pk, 'action': 'APPROVE', 'note': 'Wrong role', 'otp': self.fresh_code(self.platform)})
        self.assertIn(result.status_code, (302, 403, 404))
        item.refresh_from_db()
        self.assertEqual(item.status, 'PENDING')
        self.assertFalse(getattr(mail, 'outbox', []))

    def test_delivery_failure_keeps_pending(self):
        self.assertEqual(self.request_invite().status_code, 302)
        item = Invitation.objects.get()
        with patch('accounts.organization_security_invitation.deliver', side_effect=RuntimeError):
            self.assertEqual(self.review(item).status_code, 503)
        item.refresh_from_db()
        self.assertEqual(item.status, 'PENDING')
        self.assertIsNone(item.token_digest)
        self.assertEqual(self.review(item).status_code, 302)

    def test_existing_user_not_promoted(self):
        self.assertEqual(self.request_invite(email=self.staff.email).status_code, 409)
        self.assertFalse(Invitation.objects.exists())

    def test_revoked_platform_authority_blocks_activation(self):
        item, raw = self.approved()
        User.objects.filter(pk=self.officer.pk).update(is_active=False)
        self.assertEqual(self.activate(raw).status_code, 200)
        self.assertFalse(User.objects.filter(email=self.recipient).exists())

    def test_public_control_plane_hidden(self):
        with self.settings(ADMIN_GATEWAY_MODE='disabled'):
            self.assertEqual(self.platform_client.get(self.make_url).status_code, 404)
            self.assertEqual(self.officer_client.get(self.review_url).status_code, 404)
            self.assertEqual(self.client.get(self.activate_url).status_code, 200)
