from unittest.mock import patch

from django.core import mail
from django.core.cache import cache
from django.test import Client, override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from .models import Organization, StaffInvitation, User
from .organization_invitation import digest_code


@override_settings(EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   STAFF_INVITATION_URL='https://example.com/staff/activate/')
class StaffInvitationTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Tenant A')
        self.other = Organization.objects.create(name='Tenant B')
        self.admin = User.objects.create_user(email='admin@example.com', organization=self.org, role=User.Role.ADMIN, crm_permissions=['userManagement'])
        self.client.force_authenticate(self.admin)
        self.payload = {'name': 'Catalog Staff', 'email': 'catalog@example.com', 'role': 'OPERATIONS', 'permissions': ['products', 'categories']}
        self.url = '/api/auth/staff-invitations/'

    def issue(self):
        result = self.client.post(self.url, self.payload, format='json')
        self.assertEqual(result.status_code, 201, result.data)
        code = mail.outbox[-1].body.split('Enter this one-time activation code:\n')[1].splitlines()[0]
        self.assertNotIn(code, str(result.data))
        return code

    def activate(self, code):
        password = 'Test-staff!62-long-password'
        return self.client.post('/staff/activate/', {'code': code, 'password': password, 'confirm_password': password})

    def test_invitation_activation_once(self):
        code = self.issue()
        invite = StaffInvitation.objects.get()
        self.assertEqual(invite.token_digest, digest_code(code))
        self.assertFalse(User.objects.filter(email=self.payload['email']).exists())
        self.assertEqual(self.activate(code).status_code, 302)
        user = User.objects.get(email=self.payload['email'])
        self.assertEqual(user.organization, self.org)
        self.assertEqual(user.role, User.Role.OPERATIONS)
        self.assertEqual(set(user.crm_permissions), {'products', 'categories'})
        self.assertFalse(user.is_staff or user.is_superuser)
        self.assertTrue(user.check_password('Test-staff!62-long-password'))
        self.assertEqual(self.activate(code).status_code, 200)
        self.assertEqual(User.objects.filter(email=user.email).count(), 1)

    def test_forbidden_fields_and_roles(self):
        for change in ({'organization': self.other.pk}, {'password': 'secret'}, {'role': 'ADMIN'}, {'role': 'PLATFORM_ADMIN'}, {'role': 'CUSTOMER'}, {'permissions': ['userManagement']}, {'permissions': ['storefrontSettings']}):
            with self.subTest(change=change):
                self.assertEqual(self.client.post(self.url, {**self.payload, **change}, format='json').status_code, 400)
        self.assertFalse(StaffInvitation.objects.exists())

    def test_unauthorized_actors(self):
        for role in (User.Role.OPERATIONS, User.Role.CUSTOMER, User.Role.PLATFORM_ADMIN):
            user = User.objects.create_user(email=f'{role.lower()}@example.com', organization=self.org, role=role, crm_permissions=['userManagement'])
            self.client.force_authenticate(user)
            self.assertEqual(self.client.post(self.url, self.payload, format='json').status_code, 403)
        self.client.force_authenticate(None)
        self.assertIn(self.client.post(self.url, self.payload, format='json').status_code, (401, 403))

    def test_duplicate_and_existing_account(self):
        self.issue()
        self.assertEqual(self.client.post(self.url, self.payload, format='json').status_code, 400)
        User.objects.create_user(email='existing@example.com', organization=self.other)
        self.assertEqual(self.client.post(self.url, {**self.payload, 'email': 'existing@example.com'}, format='json').status_code, 400)

    def test_expired_or_revoked_invitation(self):
        code = self.issue()
        StaffInvitation.objects.update(expires_at=timezone.now())
        self.assertEqual(self.activate(code).status_code, 200)
        code = self.issue()
        StaffInvitation.objects.filter(token_digest=digest_code(code)).update(revoked_at=timezone.now())
        self.assertEqual(self.activate(code).status_code, 200)
        self.assertFalse(User.objects.filter(email=self.payload['email']).exists())

    def test_deactivated_issuer_invalidates_invite(self):
        code = self.issue()
        self.admin.is_active = False
        self.admin.save(update_fields=['is_active'])
        self.assertEqual(self.activate(code).status_code, 200)
        self.assertFalse(User.objects.filter(email=self.payload['email']).exists())

    def test_delivery_failure_revokes_invitation(self):
        with patch('accounts.staff_invitation_views.deliver_staff_invitation', side_effect=RuntimeError):
            self.assertEqual(self.client.post(self.url, self.payload, format='json').status_code, 502)
        self.assertIsNotNone(StaffInvitation.objects.get().revoked_at)
        self.issue()

    def test_csrf_required(self):
        code = self.issue()
        client = Client(enforce_csrf_checks=True)
        self.assertEqual(client.post('/staff/activate/', {'code': code, 'password': 'test'}).status_code, 403)
        self.assertFalse(User.objects.filter(email=self.payload['email']).exists())
