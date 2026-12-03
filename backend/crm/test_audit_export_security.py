from unittest.mock import patch

import pyotp
from cryptography.fernet import Fernet
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase, APIClient

from accounts.mfa_service import cipher
from accounts.models import Organization, TotpDevice, User
from accounts.views import issue_session_tokens
from crm.models import AuditLog
from crm.audit_safety import redact_audit_description


@override_settings(ACTION_QUOTA_ENABLED=False, ACTION_STEP_UP_REQUIRED=False,
                   STAFF_TOTP_REQUIRED=True, MFA_ENCRYPTION_KEY=Fernet.generate_key().decode(),
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class AuditExportSecurityTests(APITestCase):
    url = '/api/crm/audit-logs/export/'
    list_url = '/api/crm/audit-logs/'

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Audit tenant A')
        self.other = Organization.objects.create(name='Audit tenant B')
        self.admin = User.objects.create_user(email='audit-admin@example.com', role='ADMIN', organization=self.org)
        self.staff = User.objects.create_user(email='audit-staff@example.com', role='OPERATIONS', organization=self.org)
        self.row = AuditLog.objects.create(organization=self.org, user=self.staff, action='UPDATE', entity_type='Customer', description='Customer record updated.')
        self.foreign = AuditLog.objects.create(organization=self.other, action='UPDATE', entity_type='Customer', description='Other tenant.')
        self.seed = pyotp.random_base32()
        TotpDevice.objects.create(user=self.admin, confirmed_at=timezone.now(), encrypted_secret=cipher().encrypt(self.seed.encode()).decode())
        access, _ = issue_session_tokens(self.admin, mfa_verified=True)
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION='Bearer ' + access)

    def export(self, ids, code=None):
        headers = {} if code is None else {'HTTP_X_ACTION_OTP': code}
        return self.api.post(self.url, {'ids': ids}, format='json', **headers)

    def test_read_tracks_authorized_actor_without_raw_filters(self):
        response = self.api.get(self.list_url, {'entity_type': 'Customer'})
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn('no-store', response['Cache-Control'])
        rows = AuditLog.objects.filter(action='READ', entity_type='AuditLog')
        self.assertEqual(rows.count(), 1)
        self.assertEqual(rows.get().user_id, self.admin.pk)
        self.assertEqual(rows.get().organization_id, self.org.pk)
        self.assertNotIn('Customer', rows.get().description)
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(self.list_url).status_code, 403)
        self.assertEqual(rows.count(), 1)

    def test_export_requires_real_fresh_mfa_even_when_general_step_up_disabled(self):
        self.assertEqual(self.export([self.row.pk]).status_code, 403)
        code = pyotp.TOTP(self.seed).now()
        response = self.export([self.row.pk], code)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual([row['id'] for row in response.data['results']], [self.row.pk])
        self.assertEqual(self.export([self.row.pk], code).status_code, 403)
        records = AuditLog.objects.filter(organization=self.org, user=self.admin, action='EXPORT', entity_type='AuditLog')
        self.assertEqual(records.count(), 3)
        self.assertEqual(records.filter(description__startswith='Authorized audit export').count(), 1)
        self.assertNotIn(code, ' '.join(records.values_list('description', flat=True)))

    def test_export_never_returns_other_tenant_rows(self):
        response = self.export([self.row.pk, self.foreign.pk], pyotp.TOTP(self.seed).now())
        self.assertEqual(response.status_code, 403, response.data)
        self.assertNotIn('Other tenant.', str(response.data))
        self.assertFalse(AuditLog.objects.filter(action='EXPORT', description__startswith='Authorized audit export').exists())

    def test_staff_cannot_export_and_malformed_payload_is_rejected(self):
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.post(self.url, {'ids':[self.row.pk]}, format='json').status_code, 403)
        for ids in ([], [True], ['1'], [0], [self.row.pk]*2, list(range(1, 502))):
            self.assertEqual(self.export(ids).status_code, 400)
        self.assertEqual(self.api.post(self.url, {'ids':[self.row.pk], 'organization_id':self.other.pk}, format='json').status_code, 400)

    def test_new_credential_descriptions_redacted_and_legacy_rows_masked_on_read(self):
        for value in ('password="example secret"', 'Authorization: Bearer example-token', 'otp=123456', 'eyJhbGciOiJIUzI1NiJ9.abc.signature', 'webhook_secret=example'):
            with self.subTest(value=value):
                row = AuditLog.objects.create(organization=self.org, action='UPDATE', entity_type='User', description=value)
                row.refresh_from_db()
                self.assertEqual(row.description, redact_audit_description(value))
                self.assertIn('[REDACTED:', row.description)
        # Simulates historical data written before redaction existed.
        AuditLog.objects.filter(pk=self.row.pk).update(description='refresh_token=historical-secret')
        response = self.api.get(self.list_url)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertNotIn('historical-secret', str(response.data))
        self.assertEqual(AuditLog.objects.get(pk=self.row.pk).description, 'refresh_token=historical-secret')
        self.assertEqual(redact_audit_description('Password reset completed.'), 'Password reset completed.')

    def test_audit_write_failure_does_not_disclose_records(self):
        with patch('crm.views.AuditLog.objects.create', side_effect=RuntimeError('Audit unavailable')):
            with self.assertRaises(RuntimeError):
                self.api.get(self.list_url)
