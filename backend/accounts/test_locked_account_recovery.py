import re
import time
from unittest.mock import patch
from django.core import mail
from django.core.cache import cache
from django.test import override_settings
import pyotp
from rest_framework.test import APITestCase
from rest_framework.throttling import SimpleRateThrottle
from . import test_emergency_lock as fixtures
from .models import AccountRecoveryRequest, AccountSecurityLock, TotpDevice, AuthSession, User
from .mfa_service import cipher
from .mfa_recovery import issue_recovery_codes


@override_settings(ACTION_STEP_UP_REQUIRED=False, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True,
                   BROWSER_REFRESH_COOKIE_ENABLED=False,
                   EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class LockedAccountRecoveryTests(APITestCase):
    make_user = fixtures.EmergencyLockTests.make_user
    auth = fixtures.EmergencyLockTests.auth
    decision = fixtures.EmergencyLockTests.decision

    def setUp(self):
        cache.clear()
        fixtures.EmergencyLockTests.setUp(self)

    def login(self, locked=False):
        self.client.credentials()
        return self.client.post('/api/auth/login/', {'email':self.target.email,'password':'TestPassword123!', 'locked_recovery':locked},format='json')

    def verify(self, raw, code='', **options):
        self.client.credentials()
        return self.client.post('/api/auth/mfa/verify/', {'challenge':raw,'code':code,**options},format='json')

    def mailbox(self):
        return re.search(r'recovery code is: (\d{6})',mail.outbox[-1].body).group(1)

    def lock(self, action='LOCK_FOR_RECOVERY'):
        self.assertEqual(self.decision(self.admin,action).status_code,200)
        return AccountSecurityLock.objects.get(user=self.target)

    def intake(self, backup=None):
        login = self.login(True)
        self.assertEqual(login.status_code,202,login.data)
        self.assertTrue(login.data['locked_recovery_only'])
        result = self.verify(login.data['challenge'], backup or '', assisted=backup is None, recovery=backup is not None)
        self.assertEqual(result.status_code,202,result.data)
        result = self.verify(result.data['challenge'],self.mailbox(),recovery_email=True)
        self.assertEqual(result.status_code,202,result.data)
        self.assertNotIn('access',result.data)
        return AccountRecoveryRequest.objects.get(pk=result.data['request_id'])

    def approve(self,item,actor,action):
        self.auth(actor)
        TotpDevice.objects.filter(user=actor).update(last_counter=-1)
        return self.client.post(f'/api/auth/recovery-requests/{item.pk}/decision/', {'decision':action,'note':'Identity checked through trusted channel'},format='json',HTTP_X_ACTION_OTP=pyotp.TOTP(self.secrets[actor.pk]).now())

    def test_end_to_end_stays_locked_until_separate_unlock(self):
        device = TotpDevice.objects.get(user=self.target)
        codes = issue_recovery_codes(device)
        old_access, old_refresh = self.auth(self.target)
        incident = self.lock()
        self.assertEqual(self.login().status_code,403)
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=incident).status_code,409)
        item = self.intake(codes[0]); incident.refresh_from_db()
        self.assertEqual(item.security_incident_id,incident.pk)
        self.assertEqual(self.approve(item,self.admin,'VERIFY').status_code,200)
        self.assertEqual(self.approve(item,self.approver,'APPROVE').status_code,200)
        login = self.login(True)
        self.assertTrue(login.data['approved_recovery_available'])
        result = self.verify(login.data['challenge'],replacement_start=True)
        self.assertEqual(result.status_code,202,result.data)
        new = self.verify(result.data['challenge'],self.mailbox(),replacement_email=True)
        self.assertEqual(new.status_code,202,new.data)
        done = self.verify(new.data['challenge'],pyotp.TOTP(new.data['setup_key']).now(),replacement_totp=True)
        self.assertEqual(done.status_code,202,done.data)
        self.assertTrue(done.data['account_remains_locked'])
        self.assertNotIn('access',done.data)
        device.refresh_from_db(); incident.refresh_from_db(); self.target.refresh_from_db()
        self.assertEqual(device.recovery_codes.count(),0)
        self.assertEqual(cipher().decrypt(device.encrypted_secret.encode()).decode(),new.data['setup_key'])
        self.assertTrue(incident.authenticator_reset_at)
        self.assertTrue(self.target.security_locked_at)
        self.assertEqual(self.login().status_code,403)
        self.assertFalse(AuthSession.objects.filter(user=self.target,revoked_at__isnull=True).exists())
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=incident).status_code,200)
        incident.refresh_from_db()
        self.assertEqual(self.decision(self.approver,'APPROVE_UNLOCK',item=incident).status_code,200)
        self.client.credentials(HTTP_AUTHORIZATION='Bearer '+old_access)
        self.assertEqual(self.client.get('/api/auth/me/').status_code,401)
        self.client.credentials()
        self.assertEqual(self.client.post('/api/auth/refresh/',{'refresh':old_refresh},format='json').status_code,401)
        # Login, MFA and refresh share auth-login (10 requests/minute).
        # This end-to-end sequence has already made ten scoped requests.
        # Simulate the next throttle window without disabling throttling or
        # changing the wall clock used for challenge expiry and TOTP.
        with patch.object(SimpleRateThrottle, 'timer', staticmethod(lambda: time.time() + 61)):
            login = self.login()
            self.assertEqual(login.status_code,202,login.data)
            self.assertIn('challenge',login.data)
            totp = pyotp.TOTP(new.data['setup_key'])
            fresh_counter = max(int(time.time()) // totp.interval, device.last_counter + 1)
            fresh = totp.generate_otp(fresh_counter)
            result = self.verify(login.data['challenge'],fresh)
            self.assertEqual(result.status_code,200,result.data)
            self.assertEqual(len(result.data['recovery_codes']),10)

    def test_restricted_challenge_never_accepts_normal_totp(self):
        self.lock()
        login = self.login(True)
        self.assertEqual(login.status_code,202)
        self.assertEqual(self.verify(login.data['challenge'],pyotp.TOTP(self.secrets[self.target.pk]).now()).status_code,401)
        self.assertFalse(AuthSession.objects.filter(user=self.target,revoked_at__isnull=True).exists())
        self.assertEqual(self.verify(login.data['challenge'],replacement_start=True).status_code,401)

    def test_verified_intake_invalidates_existing_unlock_request(self):
        incident = self.lock('LOCK')
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=incident).status_code,200)
        incident.refresh_from_db()
        self.intake()
        self.assertNotEqual(self.decision(self.approver,'APPROVE_UNLOCK',item=incident).status_code,200)
        incident.refresh_from_db()
        self.assertTrue(incident.requires_authenticator_reset)
        self.assertEqual(incident.status,'LOCKED')
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=incident).status_code,409)

    def test_unlock_retires_unverified_locked_recovery_challenge(self):
        incident = self.lock('LOCK')
        login = self.login(True)
        result = self.verify(login.data['challenge'],assisted=True)
        code = self.mailbox()
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=incident).status_code,200)
        incident.refresh_from_db()
        self.assertEqual(self.decision(self.approver,'APPROVE_UNLOCK',item=incident).status_code,200)
        self.assertEqual(self.verify(result.data['challenge'],code,recovery_email=True).status_code,401)
        self.assertEqual(self.verify(login.data['challenge'],pyotp.TOTP(self.secrets[self.target.pk]).now()).status_code,401)
        self.assertEqual(self.login(True).status_code,403)

    def test_rejection_does_not_remove_reset_requirement(self):
        incident = self.lock()
        item = self.intake()
        self.assertEqual(self.approve(item,self.admin,'REJECT').status_code,200)
        incident.refresh_from_db()
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=incident).status_code,409)
        self.assertFalse(self.login(True).data['approved_recovery_available'])
        self.assertEqual(self.login().status_code,403)
