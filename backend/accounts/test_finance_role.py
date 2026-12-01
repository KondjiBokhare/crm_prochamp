from django.core import mail
from django.core.cache import cache
from django.test import override_settings
from rest_framework.test import APITestCase

from .models import Organization, User
from .test_mfa_fixtures import VerifiedAdminWrites


@override_settings(ACTION_STEP_UP_REQUIRED=True, STAFF_TOTP_REQUIRED=True, ACTION_QUOTA_ENABLED=False, EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend', STAFF_INVITATION_URL='https://example.com/staff/activate/')
class FinanceRoleTests(VerifiedAdminWrites, APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Finance test tenant')
        self.admin = User.objects.create_user(email='admin@example.com', role=User.Role.ADMIN, organization=self.org, crm_permissions=['userManagement'])
        self.authenticate_admin()

    def test_finance_invitation_activation(self):
        response = self.admin_write('post', '/api/auth/staff-invitations/', {'name': 'Finance Employee', 'email': 'finance@example.com', 'role': 'FINANCE', 'permissions': []})
        self.assertEqual(response.status_code, 201, response.data)
        code = mail.outbox[-1].body.split('Enter this one-time activation code:\n')[1].splitlines()[0]
        password = 'Test-finance!62-long-password'
        self.assertEqual(self.client.post('/staff/activate/', {'code': code, 'password': password, 'confirm_password': password}).status_code, 302)
        staff = User.objects.get(email='finance@example.com')
        self.assertEqual(staff.role, User.Role.FINANCE)
        self.assertEqual(staff.organization_id, self.org.pk)
        self.assertEqual(staff.crm_permissions, [])
        self.assertFalse(staff.is_staff or staff.is_superuser)

    def test_finance_has_no_implicit_business_or_admin_permissions(self):
        staff = User.objects.create_user(email='finance@example.com', role=User.Role.FINANCE, organization=self.org, crm_permissions=[])
        self.client.credentials()
        self.client.force_authenticate(staff)
        for path in ('/api/auth/staff/', '/api/crm/products/', '/api/crm/orders/', '/api/crm/audit-logs/'):
            with self.subTest(path=path):
                self.assertEqual(self.client.get(path).status_code, 403)
        self.assertEqual(self.client.get('/api/auth/me/').data['role'], 'FINANCE')
        self.assertEqual(self.client.get('/api/crm/notifications/').status_code, 200)
        self.assertIn('FINANCE', self.client.get('/api/auth/role-access/').data['roles'])
