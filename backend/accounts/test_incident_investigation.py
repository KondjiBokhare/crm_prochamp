"""Structured access evidence is recorded atomically and viewed only by platform roles."""
from unittest.mock import patch

import pyotp
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from crm.models import AuditLog
from .incident_investigation import access_snapshot
from .mfa_service import cipher
from .test_quota_fixtures import isolate_platform_login_budget
from .models import (Organization, PrivilegedAccountIncident, StaffAccessChange,
                     TotpDevice, User)
from .staff_invitation import issue_staff_invitation


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False,
                   ACTION_STEP_UP_REQUIRED=False,
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class IncidentInvestigationTests(TestCase):
    password = 'Investigation-test-password!9238'

    def setUp(self):
        isolate_platform_login_budget(self)
        cache.clear()
        self.org = Organization.objects.create(name='Tenant A')
        self.other = Organization.objects.create(name='Tenant B')
        self.admin = User.objects.create_user('admin@example.com', role=User.Role.ADMIN,
            organization=self.org, crm_permissions=['userManagement'])
        self.staff = User.objects.create_user('staff@example.com', role=User.Role.OPERATIONS,
            organization=self.org, crm_permissions=['products'], action_quota_limit=10)
        self.platform = User.objects.create_user('platform@example.com', self.password,
            role=User.Role.PLATFORM_ADMIN, is_staff=True)
        self.officer = User.objects.create_user('officer@example.com', self.password,
            role=User.Role.PLATFORM_SECURITY_OFFICER, is_staff=True)
        self.api = APIClient()
        self.api.force_authenticate(self.admin)
        self.staff_url = f'/api/auth/staff/{self.staff.pk}/'
        self.platform_url = reverse('platform_admin:incident_investigation')
        self.officer_url = reverse('platform_security:incident_investigation')

    def login(self, user, namespace):
        seed = pyotp.random_base32()
        TotpDevice.objects.create(user=user, confirmed_at=timezone.now(),
            encrypted_secret=cipher().encrypt(seed.encode()).decode())
        client = Client()
        response = client.post(reverse(namespace + ':login'), {'username':user.email,
            'password':self.password, 'otp':pyotp.TOTP(seed).now()})
        self.assertEqual(response.status_code, 302)
        return client

    def edit(self):
        return self.api.patch(self.staff_url, {'permissions':['products','categories'],
            'approval_authorities':{'products':'APPROVER'}, 'action_quota_limit':20}, format='json')

    def incident(self):
        return PrivilegedAccountIncident.objects.create(user=self.admin, organization=self.org,
            locked_by=self.platform, reason='Test containment')

    def test_successful_edit_records_exact_access_before_and_after(self):
        before = access_snapshot(self.staff)
        response = self.edit()
        self.assertEqual(response.status_code, 200, response.data)
        self.staff.refresh_from_db()
        change = StaffAccessChange.objects.get()
        self.assertEqual(change.before, before)
        self.assertEqual(change.after, access_snapshot(self.staff))
        self.assertEqual(change.after['approval_authorities'], {'products':'APPROVER'})
        self.assertEqual(change.after['action_quota_limit'], 20)
        self.assertEqual(change.actor_id, self.admin.pk)
        self.assertEqual(change.target_id, self.staff.pk)
        self.assertEqual(change.organization_id, self.org.pk)
        self.assertEqual(self.edit().status_code, 200)
        self.assertEqual(StaffAccessChange.objects.count(), 1)

    def test_invalid_edit_does_not_create_evidence(self):
        response = self.api.patch(self.staff_url, {'approval_authorities':{'products':'ADMIN'}}, format='json')
        self.assertEqual(response.status_code, 400)
        self.assertFalse(StaffAccessChange.objects.exists())
        self.staff.refresh_from_db()
        self.assertEqual(self.staff.approval_authorities, {})

    def test_audit_failure_rolls_back_access_update(self):
        before = access_snapshot(self.staff)
        with patch('accounts.models.StaffAccessChange.objects.create', side_effect=RuntimeError('audit unavailable')):
            with self.assertRaises(RuntimeError):
                self.edit()
        self.staff.refresh_from_db()
        self.assertEqual(access_snapshot(self.staff), before)
        self.assertFalse(StaffAccessChange.objects.exists())

    def test_incident_scope_and_current_state_comparison(self):
        self.assertEqual(self.edit().status_code, 200)
        change = StaffAccessChange.objects.get()
        invite, _ = issue_staff_invitation(actor=self.admin, email='invite@example.com', name='Invite',
            role=User.Role.SALES, permissions=[])
        AuditLog.objects.create(organization=self.org, user=self.admin, action='UPDATE', entity_type='User',
            entity_id=str(self.staff.pk), description='Historical evidence')
        StaffAccessChange.objects.create(organization=self.other, actor=self.admin, target=self.staff,
            before={}, after={})
        StaffAccessChange.objects.create(organization=self.org, actor=self.platform, target=self.staff,
            before={}, after={})
        incident = self.incident()
        StaffAccessChange.objects.create(organization=self.org, actor=self.admin, target=self.staff,
            before={}, after={})
        self.staff.action_quota_limit = 15
        self.staff.save(update_fields=['action_quota_limit'])
        for client, url in ((self.login(self.platform,'platform_admin'),self.platform_url),
                            (self.login(self.officer,'platform_security'),self.officer_url)):
            response = client.get(url, {'incident':incident.pk})
            self.assertEqual(response.status_code, 200)
            self.assertIn('no-store', response['Cache-Control'])
            self.assertEqual([row['change'].pk for row in response.context['evidence']], [change.pk])
            self.assertFalse(response.context['evidence'][0]['matches_after'])
            self.assertEqual(response.context['evidence'][0]['current']['action_quota_limit'], 15)
            self.assertEqual([item.pk for item in response.context['invitation_page']], [invite.pk])
            self.assertContains(response, 'Historical evidence')
            self.assertContains(response, 'Do not blindly restore this snapshot.')

    def test_access_requires_platform_mfa_and_is_read_only(self):
        client = Client()
        self.assertEqual(client.get(self.platform_url).status_code, 302)
        client.force_login(self.admin)
        self.assertEqual(client.get(self.officer_url).status_code, 302)
        client.force_login(self.platform)
        self.assertEqual(client.get(self.platform_url).status_code, 302)
        platform = self.login(self.platform,'platform_admin')
        self.assertEqual(platform.get(self.officer_url).status_code, 302)
        self.assertEqual(platform.post(self.platform_url, {'action':'ROLLBACK'}).status_code, 405)
        self.assertEqual(platform.get(self.platform_url, {'incident':'not-an-id'}).status_code, 404)
        self.assertFalse(StaffAccessChange.objects.exists())
