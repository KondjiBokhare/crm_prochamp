from django.test import override_settings
from rest_framework.test import APITestCase, APIClient

from .models import AuthSession, Organization, User, RefreshToken
from .test_mfa_fixtures import VerifiedAdminWrites
from .views import issue_session_tokens
from .token_service import decode_token
from crm.models import AuditLog, StaffSecurityEvent


@override_settings(ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True)
class StaffSessionManagementTests(VerifiedAdminWrites, APITestCase):
    def setUp(self):
        self.org = Organization.objects.create(name='Session tenant')
        self.other = Organization.objects.create(name='Other session tenant')
        self.admin = User.objects.create_user(email='admin@session.example', role='ADMIN', organization=self.org, crm_permissions=['userManagement'])
        self.staff = User.objects.create_user(email='staff@session.example', role='SALES', organization=self.org, crm_permissions=['products'])
        self.external = User.objects.create_user(email='other@session.example', role='SALES', organization=self.other)
        self.authenticate_admin()
        self.url = f'/api/auth/staff/{self.staff.pk}/sessions/'
        self.access, self.refresh = issue_session_tokens(self.staff, mfa_verified=True)
        self.sid = decode_token(self.access)['sid']
        self.second, self.second_refresh = issue_session_tokens(self.staff, mfa_verified=True)

    def me(self, access):
        return APIClient().get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer '+access).status_code

    def test_list_tenant_only_and_no_credentials(self):
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(len(response.data['results']), 2)
        self.assertEqual(set(response.data['results'][0]), {'id', 'created_at', 'expires_at', 'mfa_verified'})
        self.assertEqual(self.client.get(f'/api/auth/staff/{self.external.pk}/sessions/').status_code, 404)
        self.assertEqual(self.client.get(f'/api/auth/staff/{self.admin.pk}/sessions/').status_code, 404)
        self.assertEqual(APIClient().get(self.url, HTTP_AUTHORIZATION='Bearer '+self.access).status_code, 403)

    def test_revoke_requires_mfa_and_limits_scope(self):
        body = {'session_id':self.sid, 'reason':'Investigate compromised session'}
        self.assertEqual(self.client.post(self.url, body, format='json').status_code, 403)
        response = self.admin_write('post', self.url, body)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['revoked'], 1)
        self.assertEqual(self.me(self.access), 401)
        self.assertEqual(self.me(self.second), 200)
        self.assertTrue(AuditLog.objects.filter(organization=self.org, user=self.admin, entity_id=str(self.staff.pk), description__contains='Staff session revocation').exists())

    def test_revoke_all_and_refresh_rejected(self):
        response = self.admin_write('post', self.url, {'session_id':None,'reason':'Contain suspected compromise'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data['revoked'], 2)
        self.assertFalse(AuthSession.objects.filter(user=self.staff, revoked_at__isnull=True).exists())
        self.assertFalse(RefreshToken.objects.filter(user=self.staff, revoked_at__isnull=True).exists())
        self.assertEqual(APIClient().post('/api/auth/refresh/', {'refresh':self.second_refresh}, format='json').status_code, 401)

    def test_reuse_generates_tenant_alert(self):
        client = APIClient()
        rotated = client.post('/api/auth/refresh/', {'refresh':self.refresh}, format='json')
        self.assertEqual(rotated.status_code, 200, rotated.data)
        with self.captureOnCommitCallbacks(execute=True):
            replay = client.post('/api/auth/refresh/', {'refresh':self.refresh}, format='json')
        self.assertEqual(replay.status_code, 401)
        self.assertEqual(self.me(rotated.data['access']), 401)
        self.assertTrue(StaffSecurityEvent.objects.filter(organization=self.org, actor_id=self.staff.pk, kind='REFRESH_TOKEN_REUSE').exists())

    def test_changed_staff_permissions_invalidate_sessions(self):
        response = self.admin_write('patch', f'/api/auth/staff/{self.staff.pk}/', {'permissions':['coupons']})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(self.me(self.access), 401)
        self.assertEqual(self.me(self.second), 401)
