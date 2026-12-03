"""Privileged containment is independent from account restoration."""
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.test import APIClient

from .mfa_service import cipher
from .test_quota_fixtures import isolate_platform_login_budget
from .models import (AuthSession, MfaLoginChallenge, Organization, PrivilegedAccountIncident,
                     StaffInvitation, TotpDevice, User)
from .platform_mfa import SESSION_KEY
from .staff_invitation import issue_staff_invitation
from .views import issue_session_tokens


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False,
                   CACHES={'default': {'BACKEND': 'django.core.cache.backends.locmem.LocMemCache'}})
class PrivilegedIncidentTests(TestCase):
    password = 'Testing-Privileged-Password!9238'

    def setUp(self, *, isolate_quota=True):
        if isolate_quota:
            isolate_platform_login_budget(self)
        cache.clear()
        self.org = Organization.objects.create(name='Tenant')
        self.admin = User.objects.create_user('tenant-admin@example.com', self.password, role=User.Role.ADMIN,
            organization=self.org, crm_permissions=['userManagement'])
        self.staff = User.objects.create_user('staff@example.com', self.password, role=User.Role.SALES, organization=self.org)
        self.platform = User.objects.create_user('platform@example.com', self.password, role=User.Role.PLATFORM_ADMIN, is_staff=True)
        self.officer = User.objects.create_user('officer@example.com', self.password, role=User.Role.PLATFORM_SECURITY_OFFICER, is_staff=True)
        self.seeds = {}
        for user in (self.platform, self.officer, self.admin):
            seed = self.seeds[user.pk] = pyotp.random_base32()
            TotpDevice.objects.create(user=user, confirmed_at=timezone.now(), encrypted_secret=cipher().encrypt(seed.encode()).decode())
        self.platform_client, self.officer_client = Client(), Client()
        for client, namespace, user in ((self.platform_client,'platform_admin',self.platform),(self.officer_client,'platform_security',self.officer)):
            self.assertEqual(client.post(reverse(namespace+':login'), {'username':user.email,'password':self.password,
                'otp':pyotp.TOTP(self.seeds[user.pk]).now()}).status_code,302)
        self.admin_url = reverse('platform_admin:privileged_incidents')
        self.officer_url = reverse('platform_security:privileged_incidents')

    def fresh_code(self, user):
        # Verifier permits the adjacent time step; use a genuinely unused counter.
        device = TotpDevice.objects.get(user=user)
        counter = max(int(timezone.now().timestamp()) // 30, device.last_counter + 1)
        return pyotp.TOTP(self.seeds[user.pk]).generate_otp(counter)

    def lock(self, **changes):
        data = {'target':self.admin.pk,'action':'LOCK','note':'Reported compromise','otp':self.fresh_code(self.platform)}
        return self.platform_client.post(self.admin_url, {**data, **changes})

    def test_containment_revokes_sessions_and_invitation(self):
        access, refresh = issue_session_tokens(self.admin, mfa_verified=True)
        invite, _ = issue_staff_invitation(actor=self.admin, email='invite@example.com', name='Invite', role=User.Role.SALES, permissions=[])
        MfaLoginChallenge.objects.create(user=self.admin, token_digest='x'*64, password_digest='y'*64, expires_at=timezone.now()+timedelta(minutes=5))
        self.assertEqual(self.lock().status_code,302)
        self.admin.refresh_from_db(); invite.refresh_from_db()
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertIsNotNone(invite.revoked_at)
        self.assertFalse(AuthSession.objects.filter(user=self.admin,revoked_at__isnull=True).exists())
        self.assertFalse(self.admin.refresh_tokens.filter(revoked_at__isnull=True).exists())
        self.assertFalse(MfaLoginChallenge.objects.filter(user=self.admin).exists())
        api=APIClient(); api.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        self.assertEqual(api.get('/api/auth/me/').status_code,401)
        api.credentials()
        self.assertEqual(api.post('/api/auth/refresh/',{'refresh':refresh},format='json').status_code,401)
        self.assertEqual(api.post('/api/auth/login/',{'email':self.admin.email,'password':self.password},format='json').status_code,403)
        with self.assertRaises(ValidationError):
            issue_staff_invitation(actor=self.admin,email='later@example.com',name='Later',role=User.Role.SALES,permissions=[])
        self.assertEqual(PrivilegedAccountIncident.objects.get().revoked_invitations,1)

    def test_independent_review_never_unlocks(self):
        self.assertEqual(self.lock().status_code,302)
        incident = PrivilegedAccountIncident.objects.get()
        data={'target':incident.pk,'action':'REVIEW','note':'Evidence confirmed','otp':self.fresh_code(self.officer)}
        self.assertEqual(self.officer_client.post(self.officer_url,data).status_code,302)
        incident.refresh_from_db(); self.admin.refresh_from_db()
        self.assertEqual(incident.status,'REVIEW_CONFIRMED')
        self.assertEqual(incident.reviewed_by_id,self.officer.pk)
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertEqual(self.officer_client.post(self.officer_url,data).status_code,409)
        self.assertEqual(self.platform_client.post(self.admin_url,{**data,'action':'UNLOCK'}).status_code,400)

    def test_rejected_review_preserves_lock(self):
        self.assertEqual(self.lock().status_code,302)
        incident=PrivilegedAccountIncident.objects.get()
        self.assertEqual(self.officer_client.post(self.officer_url,{'target':incident.pk,'action':'REJECT','note':'Insufficient evidence','otp':self.fresh_code(self.officer)}).status_code,302)
        self.admin.refresh_from_db(); incident.refresh_from_db()
        self.assertEqual(incident.status,'REVIEW_REJECTED')
        self.assertIsNotNone(self.admin.security_locked_at)

    def test_role_and_target_restrictions(self):
        self.assertEqual(self.platform_client.get(self.officer_url).status_code,302)
        self.assertEqual(self.officer_client.get(self.admin_url).status_code,302)
        self.assertEqual(self.officer_client.post(self.officer_url,{'target':self.admin.pk,'action':'LOCK','note':'Forbidden','otp':self.fresh_code(self.officer)}).status_code,403)
        for target in (self.staff,self.platform,self.officer):
            self.assertEqual(self.lock(target=target.pk).status_code,404)
        self.assertFalse(PrivilegedAccountIncident.objects.exists())

    def test_mfa_replay_missing_and_revoked_session(self):
        device=TotpDevice.objects.get(user=self.platform)
        old=pyotp.TOTP(self.seeds[self.platform.pk]).generate_otp(device.last_counter)
        self.assertEqual(self.platform_client.post(self.admin_url,{'target':self.admin.pk,'action':'LOCK','note':'Reason','otp':old}).status_code,403)
        self.assertEqual(self.platform_client.post(self.admin_url,{'target':self.admin.pk,'action':'LOCK','note':'Reason','otp':''}).status_code,400)
        AuthSession.objects.filter(pk=self.platform_client.session[SESSION_KEY]).update(revoked_at=timezone.now())
        self.assertEqual(self.lock().status_code,302)
        self.assertFalse(PrivilegedAccountIncident.objects.exists())

    @override_settings(EMAIL_PROVIDER='smtp')
    def test_alert_failure_does_not_undo_lock(self):
        with patch('accounts.privileged_incidents.send_mail',side_effect=RuntimeError('offline')):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.lock().status_code,302)
        self.admin.refresh_from_db()
        self.assertIsNotNone(self.admin.security_locked_at)
        self.assertFalse(PrivilegedAccountIncident.objects.get().alert_sent)
