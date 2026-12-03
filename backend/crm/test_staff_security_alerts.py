from datetime import datetime, timedelta, timezone as utc_timezone
from unittest.mock import patch
from django.db import DatabaseError
from django.test import override_settings
from rest_framework.exceptions import Throttled, PermissionDenied
from rest_framework.test import APITestCase
from accounts.action_quotas import StaffQuotaExceeded
from accounts.models import Organization, User
from config.exceptions import custom_exception_handler
from crm.models import AuditLog, StaffSecurityEvent
from crm.security_alerts import record_staff_event, recent_alerts
from types import SimpleNamespace


@override_settings(ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=False)
class StaffSecurityAlertTests(APITestCase):
    url = '/api/crm/audit-logs/security-alerts/'

    def setUp(self):
        self.org = Organization.objects.create(name='Alert tenant')
        self.other = Organization.objects.create(name='Other alert tenant')
        self.admin = User.objects.create_user(email='alerts-admin@example.com', role='ADMIN', organization=self.org)
        self.staff = User.objects.create_user(email='alerts-staff@example.com', role='OPERATIONS', organization=self.org)
        self.foreign = User.objects.create_user(email='foreign-alerts@example.com', role='ADMIN', organization=self.other)
        self.now = datetime(2026, 12, 3, 0, 3, tzinfo=utc_timezone.utc)
        clock = patch('crm.security_alerts.timezone.now', return_value=self.now)
        clock.start(); self.addCleanup(clock.stop)

    def test_thresholds_aggregation_and_tenant_scope(self):
        for _ in range(2):
            record_staff_event(self.staff, 'ACTION_MFA_INVALID')
        self.assertEqual(recent_alerts(self.org.pk)['results'], [])
        for _ in range(3):
            record_staff_event(self.staff, 'ACTION_MFA_INVALID')
            record_staff_event(self.foreign, 'ACTION_QUOTA_DENIED')
        self.client.force_authenticate(self.admin)
        response = self.client.get(self.url)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(len(response.data['results']), 1)
        self.assertEqual(response.data['results'][0]['event_count'], 5)
        self.assertNotIn(self.foreign.email, str(response.data))
        self.assertEqual(self.client.get(self.url, {'organization_id':self.other.pk}).status_code, 400)
        self.assertEqual(self.client.post(self.url, {}, format='json').status_code, 405)
        self.client.force_authenticate(self.staff)
        self.assertEqual(self.client.get(self.url).status_code, 403)

    def test_permission_denials_and_specific_quota_not_generic_rate_limit(self):
        self.client.force_authenticate(self.staff)
        for _ in range(5):
            self.assertEqual(self.client.get('/api/crm/audit-logs/').status_code, 403)
        ctx = {'request':SimpleNamespace(user=self.staff)}
        for _ in range(3):
            self.assertEqual(custom_exception_handler(Throttled(wait=5), ctx).status_code, 429)
            self.assertEqual(custom_exception_handler(StaffQuotaExceeded(wait=5), ctx).status_code, 429)
        self.assertEqual(dict(StaffSecurityEvent.objects.filter(organization=self.org).values_list('kind','event_count')), {'PERMISSION_DENIED':5,'ACTION_QUOTA_DENIED':3})

    def test_integrity_failure_alert_does_not_modify_damaged_chain(self):
        row = AuditLog.objects.create(organization=self.org, user=self.staff, action='CREATE', entity_type='Product')
        AuditLog.objects.filter(pk=row.pk).update(description='Changed evidence')
        self.client.force_authenticate(self.admin)
        result = self.client.post('/api/crm/audit-logs/integrity/', {}, format='json')
        self.assertEqual(result.data['status'], 'FAILED')
        self.assertEqual(AuditLog.objects.filter(organization=self.org).count(), 1)
        alerts = self.client.get(self.url).data['results']
        self.assertEqual([(r['kind'],r['severity']) for r in alerts], [('AUDIT_INTEGRITY_FAILED','CRITICAL')])

    def test_windows_and_expired_alerts(self):
        for _ in range(3):
            record_staff_event(self.staff, 'ACTION_MFA_INVALID')
        with patch('crm.security_alerts.timezone.now', return_value=self.now + timedelta(minutes=15)):
            record_staff_event(self.staff, 'ACTION_MFA_INVALID')
            self.assertEqual(len(recent_alerts(self.org.pk)['results']), 1)
        self.assertEqual(StaffSecurityEvent.objects.count(), 2)
        with patch('crm.security_alerts.timezone.now', return_value=self.now + timedelta(hours=25)):
            self.assertEqual(recent_alerts(self.org.pk)['results'], [])

    def test_telemetry_database_failure_does_not_change_denial(self):
        with patch('crm.models.StaffSecurityEvent.objects.select_for_update', side_effect=DatabaseError('private details')):
            response = custom_exception_handler(PermissionDenied(), {'request':SimpleNamespace(user=self.staff)})
        self.assertEqual(response.status_code, 403)
        self.assertNotIn('private details', str(response.data))
