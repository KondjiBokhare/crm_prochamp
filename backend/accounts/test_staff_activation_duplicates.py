from datetime import timedelta
from unittest.mock import patch

from django.db import OperationalError
from django.test import TestCase, override_settings
from django.utils import timezone

from .models import Organization, StaffInvitation, User
from .organization_invitation import digest_code


@override_settings(STAFF_INVITATION_URL='https://example.com/staff/activate/')
class StaffActivationDuplicateTests(TestCase):
    def setUp(self):
        org = Organization.objects.create(name='Activation tenant')
        issuer = User.objects.create_user(email='issuer@example.com', organization=org,
            role=User.Role.ADMIN, crm_permissions=['userManagement'])
        self.invite = StaffInvitation.objects.create(organization=org, email='newstaff@example.com',
            name='New Staff', role=User.Role.OPERATIONS, permissions=['categories'], created_by=issuer,
            token_digest=digest_code('test-invite-code'), expires_at=timezone.now() + timedelta(hours=1))
        self.data = {'code': 'test-invite-code', 'password': 'Unique-test-password!739',
                     'confirm_password': 'Unique-test-password!739'}
        self.url = '/staff/activate/'

    def test_activation_form_has_immediate_submit_guard(self):
        response = self.client.get(self.url)
        self.assertContains(response, 'staff-activation-form')
        self.assertContains(response, 'button.disabled = true')
        self.assertContains(response, 'event.preventDefault()')

    def test_invitation_cannot_create_two_accounts(self):
        self.assertEqual(self.client.post(self.url, self.data).status_code, 302)
        self.assertEqual(self.client.post(self.url, self.data).status_code, 200)
        self.assertEqual(User.objects.filter(email=self.invite.email).count(), 1)
        self.invite.refresh_from_db()
        self.assertIsNotNone(self.invite.accepted_user_id)

    def test_sqlite_contention_returns_retryable_conflict(self):
        with patch('accounts.staff_invitation_views.is_sqlite_write_contention', return_value=True), \
             patch('accounts.staff_invitation_views.accept_staff_invitation', side_effect=OperationalError('database is locked')):
            response = self.client.post(self.url, self.data)
        self.assertEqual(response.status_code, 409)
        self.assertContains(response, 'Check whether activation succeeded', status_code=409)
        self.assertFalse(User.objects.filter(email=self.invite.email).exists())
        self.assertEqual(self.client.post(self.url, self.data).status_code, 302)
