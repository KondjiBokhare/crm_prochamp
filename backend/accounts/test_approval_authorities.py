from django.test import override_settings
from .test_mfa_fixtures import VerifiedAdminWrites
from rest_framework.test import APITestCase
from .models import Organization, User
from .approval_authorities import has_approval_authority
from crm.models import AuditLog


@override_settings(ACTION_STEP_UP_REQUIRED=True, STAFF_TOTP_REQUIRED=True, ACTION_QUOTA_ENABLED=False)
class ApprovalAuthorityTests(VerifiedAdminWrites, APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Org A')
        self.other = Organization.objects.create(name='Org B')
        self.admin = User.objects.create_user(email='admin@example.com', role='ADMIN', organization=self.org, crm_permissions=['userManagement'])
        self.staff = User.objects.create_user(email='staff@example.com', role='OPERATIONS', organization=self.org, crm_permissions=['categories', 'products'])
        self.authenticate_admin()
        self.url = f'/api/auth/staff/{self.staff.pk}/'

    def test_explicit_grant_and_audit(self):
        self.assertEqual(self.staff.approval_authorities, {})
        response = self.admin_write('patch', self.url, {'approval_authorities': {'categories': 'REVIEWER', 'products': 'MAKER'}})
        self.assertEqual(response.status_code, 200, response.data)
        self.staff.refresh_from_db()
        self.assertTrue(has_approval_authority(self.staff, organization_id=self.org.pk, module='categories', stage='REVIEWER'))
        self.assertFalse(has_approval_authority(self.staff, organization_id=self.other.pk, module='categories', stage='REVIEWER'))
        self.assertFalse(has_approval_authority(self.staff, organization_id=self.org.pk, module='categories', stage='APPROVER'))
        self.assertTrue(AuditLog.objects.filter(organization=self.org, user=self.admin, entity_id=str(self.staff.pk), action='UPDATE').exists())
        self.client.credentials()
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get('/api/auth/me/').data['approval_authorities']['categories'], 'REVIEWER')

    def test_invalid_stage_module_or_department(self):
        for grants in ({'categories': 'ADMIN'}, {'categories': ['MAKER', 'APPROVER']}, {'support': 'APPROVER'}, {'userManagement': 'MAKER'}, {'inventory': 'MAKER'}):
            with self.subTest(grants=grants):
                self.assertEqual(self.admin_write('patch', self.url, {'approval_authorities': grants}).status_code, 400)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.approval_authorities, {})

    def test_remove_page_revokes_authority(self):
        self.staff.approval_authorities = {'categories': 'MAKER', 'products': 'REVIEWER'}
        self.staff.save(update_fields=['approval_authorities'])
        response = self.admin_write('patch', self.url, {'permissions': ['products']})
        self.assertEqual(response.status_code, 200, response.data)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.approval_authorities, {'products': 'REVIEWER'})

    def test_cannot_edit_other_tenant_or_self(self):
        foreign = User.objects.create_user(email='other@example.com', role='OPERATIONS', organization=self.other, crm_permissions=['products'])
        data = {'approval_authorities': {'products': 'MAKER'}}
        self.assertEqual(self.admin_write('patch', f'/api/auth/staff/{foreign.pk}/', data).status_code, 404)
        self.assertEqual(self.admin_write('patch', f'/api/auth/staff/{self.admin.pk}/', data).status_code, 400)
        self.client.credentials()
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.patch(self.url, data, format='json').status_code, 403)

    def test_inactive_or_privileged_accounts_cannot_use_grant(self):
        self.staff.approval_authorities = {'products': 'APPROVER'}
        for attr in ('is_staff', 'is_superuser'):
            setattr(self.staff, attr, True)
            self.assertFalse(has_approval_authority(self.staff, organization_id=self.org.pk, module='products', stage='APPROVER'))
            setattr(self.staff, attr, False)
        self.staff.is_active = False
        self.assertFalse(has_approval_authority(self.staff, organization_id=self.org.pk, module='products', stage='APPROVER'))

    def test_grants_can_be_removed(self):
        self.staff.approval_authorities = {'products': 'APPROVER'}
        self.staff.save(update_fields=['approval_authorities'])
        self.assertEqual(self.admin_write('patch', self.url, {'approval_authorities': {}}).status_code, 200)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.approval_authorities, {})
