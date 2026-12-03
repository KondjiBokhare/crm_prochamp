from unittest.mock import patch
from datetime import timedelta
from django.core.cache import cache
from django.test import override_settings
from django.utils import timezone
import pyotp
from rest_framework.test import APITestCase
from .models import AccountRecoveryRequest, AccountSecurityLock, AuthSession, MfaLoginChallenge, Organization, RefreshToken, TotpDevice, User
from .mfa_service import cipher, digest, password_digest
from .views import issue_session_tokens


@override_settings(ACTION_STEP_UP_REQUIRED=False, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True)
class EmergencyLockTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Tenant A')
        self.other_org = Organization.objects.create(name='Tenant B')
        self.secrets = {}
        self.admin = self.make_user('admin', 'ADMIN', crm_permissions=['userManagement'])
        self.approver = self.make_user('security', 'MANAGEMENT', security_recovery_approver=True)
        self.target = self.make_user('staff', 'OPERATIONS')
        self.other = self.make_user('other', 'OPERATIONS', organization=self.other_org)
        self.queue = '/api/auth/security-locks/'

    def make_user(self, name, role, **extra):
        extra.setdefault('organization', self.org)
        user = User.objects.create_user(email=name+'@example.com', password='TestPassword123!', role=role, **extra)
        secret = pyotp.random_base32()
        self.secrets[user.pk] = secret
        TotpDevice.objects.create(user=user, encrypted_secret=cipher().encrypt(secret.encode()).decode(), confirmed_at=timezone.now())
        return user

    def auth(self, user):
        access, refresh = issue_session_tokens(user, mfa_verified=True)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+access)
        return access, refresh

    def decision(self, actor, action, *, target=None, item=None, otp=True, fresh=True):
        target = target or self.target
        self.auth(actor)
        if otp and fresh:
            # Simulate the next authenticator period between separate authorized actions.
            # Replay protection itself has dedicated tests; no production reset is exposed.
            TotpDevice.objects.filter(user=actor).update(last_counter=-1)
        headers = {'HTTP_X_ACTION_OTP': pyotp.TOTP(self.secrets[actor.pk]).now()} if otp else {}
        body = {'decision': action, 'note': 'Verified security incident'}
        if item:
            body.update(incident_id=item.pk, revision=item.revision)
        return self.client.post(f'{self.queue}{target.pk}/decision/', body, format='json', **headers)

    def test_lock_revokes_sessions_tokens_and_login_challenge(self):
        access, refresh = self.auth(self.target)
        MfaLoginChallenge.objects.create(user=self.target, token_digest=digest('test-challenge'), password_digest=password_digest(self.target), expires_at=timezone.now()+timedelta(minutes=5))
        with patch('accounts.emergency_lock.notify') as notify:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(self.decision(self.admin, 'LOCK').status_code,200)
            notify.assert_called_once()
        self.target.refresh_from_db()
        self.assertTrue(self.target.security_locked_at)
        self.assertTrue(self.target.is_active)
        self.assertFalse(AuthSession.objects.filter(user=self.target, revoked_at__isnull=True).exists())
        self.assertFalse(RefreshToken.objects.filter(user=self.target, revoked_at__isnull=True).exists())
        self.assertFalse(MfaLoginChallenge.objects.filter(user=self.target).exists())
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+access)
        self.assertEqual(self.client.get('/api/auth/me/').status_code,401)
        self.client.credentials()
        self.assertNotEqual(self.client.post('/api/auth/refresh/', {'refresh':refresh},format='json').status_code,200)
        self.assertEqual(self.client.post('/api/auth/login/', {'email':self.target.email,'password':'TestPassword123!'},format='json').status_code,403)

    def test_independent_unlock_and_old_session_stays_revoked(self):
        access, _ = self.auth(self.target)
        self.assertEqual(self.decision(self.admin,'LOCK').status_code,200)
        incident = AccountSecurityLock.objects.get(user=self.target)
        self.auth(self.approver)
        self.assertEqual(self.client.get(self.queue).data['incidents'],[])
        self.assertEqual(self.decision(self.approver,'APPROVE_UNLOCK',item=incident).status_code,404)
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=incident).status_code,200)
        incident.refresh_from_db()
        self.assertEqual(self.decision(self.admin,'APPROVE_UNLOCK',item=incident).status_code,400)
        self.assertEqual(self.decision(self.approver,'APPROVE_UNLOCK',item=incident).status_code,200)
        self.target.refresh_from_db(); incident.refresh_from_db()
        self.assertIsNone(self.target.security_locked_at)
        self.assertEqual(incident.status,'UNLOCKED')
        self.assertEqual(len(incident.history),3)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+access)
        self.assertEqual(self.client.get('/api/auth/me/').status_code,401)

    def test_rejection_preserves_lock_and_allows_new_request(self):
        self.assertEqual(self.decision(self.admin,'LOCK').status_code,200)
        item = AccountSecurityLock.objects.get(user=self.target)
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=item).status_code,200)
        item.refresh_from_db()
        self.assertEqual(self.decision(self.approver,'REJECT_UNLOCK',item=item).status_code,200)
        self.target.refresh_from_db(); item.refresh_from_db()
        self.assertTrue(self.target.security_locked_at)
        self.assertEqual(item.status,'UNLOCK_REJECTED')
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=item).status_code,200)
        item.refresh_from_db()
        self.assertEqual(len(item.history),4)
        self.assertEqual(item.history[2]['action'],'REJECT_UNLOCK')

    def test_tenant_and_privileged_targets_denied(self):
        for target in (self.other,self.admin,self.approver):
            self.assertEqual(self.decision(self.admin,'LOCK',target=target).status_code,404)
        self.assertEqual(self.decision(self.target,'LOCK',target=self.other).status_code,403)
        self.assertFalse(AccountSecurityLock.objects.exists())

    def test_fresh_mfa_required(self):
        self.assertEqual(self.decision(self.admin,'LOCK',otp=False).status_code,403)
        self.assertFalse(AccountSecurityLock.objects.exists())

    def test_stale_revision_and_revoked_reviewer_denied(self):
        self.assertEqual(self.decision(self.admin,'LOCK').status_code,200)
        item = AccountSecurityLock.objects.get(user=self.target)
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=item).status_code,200)
        self.assertEqual(self.decision(self.approver,'APPROVE_UNLOCK',item=item).status_code,409)
        item.refresh_from_db()
        User.objects.filter(pk=self.admin.pk).update(crm_permissions=[])
        self.assertEqual(self.decision(self.approver,'APPROVE_UNLOCK',item=item).status_code,409)
        self.target.refresh_from_db()
        self.assertTrue(self.target.security_locked_at)

    def test_lock_cancels_recovery_and_email_failure_does_not_undo_lock(self):
        item = AccountRecoveryRequest.objects.create(user=self.target, organization=self.org,
            method='ASSISTED', status='APPROVED', token_digest=digest('approved-recovery'),
            password_digest=password_digest(self.target), expires_at=timezone.now()+timedelta(hours=1),
            email_digest='unused', replacement_secret='unused', replacement_expires_at=timezone.now()+timedelta(minutes=5))
        with override_settings(EMAIL_PROVIDER='smtp'):
            with patch('accounts.emergency_lock.send_mail', side_effect=RuntimeError('mail unavailable')):
                with self.captureOnCommitCallbacks(execute=True):
                    self.assertEqual(self.decision(self.admin,'LOCK').status_code,200)
        item.refresh_from_db(); self.target.refresh_from_db()
        self.assertTrue(self.target.security_locked_at)
        self.assertEqual(item.status,'EXPIRED')
        self.assertEqual(item.replacement_secret,'')
        self.assertFalse(AccountSecurityLock.objects.get(user=self.target).alert_sent)
