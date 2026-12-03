import pyotp
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from .mfa_service import cipher
from .models import Organization, StaffInvitation, TotpDevice, User
from .views import issue_session_tokens


@override_settings(ACTION_STEP_UP_REQUIRED=True, ACTION_QUOTA_ENABLED=False,
                   STAFF_TOTP_REQUIRED=True, EMAIL_PROVIDER='smtp',
                   EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
                   STAFF_INVITATION_URL='https://example.com/staff/activate/')
class ActionMfaTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Tenant A')
        self.admin = User.objects.create_user(email='admin@example.com', role='ADMIN', organization=self.org, crm_permissions=['userManagement'])
        self.staff = User.objects.create_user(email='staff@example.com', role='OPERATIONS', organization=self.org, crm_permissions=['products'])
        self.secret = pyotp.random_base32()
        self.device = TotpDevice.objects.create(user=self.admin, encrypted_secret=cipher().encrypt(self.secret.encode()).decode(), confirmed_at=timezone.now())
        access, _ = issue_session_tokens(self.admin, mfa_verified=True)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + access)
        self.url = f'/api/auth/staff/{self.staff.pk}/'
        self.data = {'approval_authorities': {'products': 'MAKER'}}

    def submit(self, code=None):
        headers = {} if code is None else {'HTTP_X_ACTION_OTP': code}
        return self.client.patch(self.url, self.data, format='json', **headers)

    def test_missing_code_blocks_write_not_read(self):
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.assertEqual(self.submit().status_code, 403)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.approval_authorities, {})

    def test_fresh_code_allows_one_write_only(self):
        code = pyotp.TOTP(self.secret).now()
        self.assertEqual(self.submit(code).status_code, 200)
        self.assertEqual(self.submit(code).status_code, 403)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.approval_authorities, self.data['approval_authorities'])

    def test_login_counter_cannot_be_reused(self):
        totp = pyotp.TOTP(self.secret)
        now = timezone.now()
        self.device.last_counter = int(now.timestamp()) // totp.interval
        self.device.save(update_fields=['last_counter'])
        self.assertEqual(self.submit(totp.generate_otp(self.device.last_counter)).status_code, 403)

    def test_failure_budget_persisted_and_shared(self):
        for _ in range(5):
            self.assertEqual(self.submit('not-a-code').status_code, 403)
        self.device.refresh_from_db()
        self.assertEqual(self.device.failure_count, 5)
        self.assertEqual(self.submit(pyotp.TOTP(self.secret).now()).status_code, 429)
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.approval_authorities, {})

    def test_invalid_action_mfa_records_security_signal(self):
        from unittest.mock import patch
        from crm.models import StaffSecurityEvent
        from crm.security_alerts import recent_alerts
        now = timezone.now()
        with patch('crm.security_alerts.timezone.now', return_value=now):
            self.assertEqual(self.submit().status_code, 403)
            self.assertFalse(StaffSecurityEvent.objects.exists())
            for _ in range(3):
                self.assertEqual(self.submit('not-a-code').status_code, 403)
            row = StaffSecurityEvent.objects.get(organization=self.org, actor_id=self.admin.pk)
            self.assertEqual((row.kind, row.event_count), ('ACTION_MFA_INVALID', 3))
            self.assertEqual(recent_alerts(self.org.pk)['results'][0]['severity'], 'HIGH')

    def test_invitation_requires_fresh_code(self):
        data = {'name':'New Staff', 'email':'new@example.com', 'role':'OPERATIONS', 'permissions':['products']}
        url = '/api/auth/staff-invitations/'
        self.assertEqual(self.client.post(url, data, format='json').status_code, 403)
        self.assertFalse(StaffInvitation.objects.exists())
        code = pyotp.TOTP(self.secret).now()
        self.assertEqual(self.client.post(url, data, format='json', HTTP_X_ACTION_OTP=code).status_code, 201)
        self.assertEqual(self.submit(code).status_code, 403)
        self.assertEqual(StaffInvitation.objects.count(), 1)

    def test_unverified_session_cannot_use_code(self):
        access, _ = issue_session_tokens(self.admin, mfa_verified=False)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer ' + access)
        self.assertEqual(self.submit(pyotp.TOTP(self.secret).now()).status_code, 401)
