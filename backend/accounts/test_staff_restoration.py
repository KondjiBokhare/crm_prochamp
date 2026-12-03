"""Independent restoration and mandatory credential replacement regression tests."""
from datetime import timedelta
from unittest.mock import patch

import pyotp
from django.test import TestCase, override_settings
from django.urls import reverse
from rest_framework.test import APITestCase, APIClient

from . import test_staff_remediation as remediation_fixtures
from . import test_locked_account_recovery as locked_fixtures
from .mfa_service import cipher
from .test_platform_totp_fixtures import consumed_platform_otp
from .models import AccountSecurityLock, StaffAccountRemediation, StaffAccountRestoration, TotpDevice


@override_settings(PLATFORM_ADMIN_ENABLED=True, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True,
                   CACHES={'default':{'BACKEND':'django.core.cache.backends.locmem.LocMemCache'}})
class StaffRestorationTests(TestCase):
    password = remediation_fixtures.StaffRemediationTests.password
    code = remediation_fixtures.StaffRemediationTests.code
    login = remediation_fixtures.StaffRemediationTests.login

    def setUp(self):
        remediation_fixtures.StaffRemediationTests.setUp(self)
        self.assertEqual(remediation_fixtures.StaffRemediationTests.request(self).status_code,302)
        self.assertEqual(remediation_fixtures.StaffRemediationTests.decision(self).status_code,302)
        self.suspension=StaffAccountRemediation.objects.get()
        self.staff.refresh_from_db()
        self.assertFalse(self.staff.is_active)
        self.seed=pyotp.random_base32()
        TotpDevice.objects.create(user=self.staff,confirmed_at=self.clock,encrypted_secret=cipher().encrypt(self.seed.encode()).decode())
        self.incident.status='RESOLVED'; self.incident.resolved_at=self.clock; self.incident.save()
        self.admin.security_locked_at=None; self.admin.save(update_fields=['security_locked_at'])
        self.maker_url=reverse('platform_admin:staff_restoration')
        self.checker_url=reverse('platform_security:staff_restoration')

    def request(self,**changes):
        self.clock+=timedelta(seconds=31)
        return self.maker.post(self.maker_url,{'target':self.suspension.pk,'action':'REQUEST','note':'Employee independently identified and cleared','otp':self.code(self.platform),**changes})

    def decision(self,action='APPROVE',**changes):
        self.clock+=timedelta(seconds=31)
        return self.checker.post(self.checker_url,{'target':StaffAccountRestoration.objects.latest('pk').pk,'action':action,'note':'Independent identity investigation completed','otp':self.code(self.officer),**changes})

    def test_approval_restores_only_to_locked_state_with_no_permissions(self):
        self.assertEqual(self.request().status_code,302)
        self.staff.refresh_from_db(); self.assertFalse(self.staff.is_active)
        self.assertEqual(self.decision().status_code,302)
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.is_active)
        self.assertIsNotNone(self.staff.security_locked_at)
        self.assertEqual(self.staff.crm_permissions,[])
        self.assertEqual(self.staff.approval_authorities,{})
        lock=StaffAccountRestoration.objects.get().recovery_lock
        self.assertTrue(lock.requires_authenticator_reset and lock.requires_password_reset)
        self.assertIsNone(lock.authenticator_reset_at)
        api=APIClient()
        self.assertEqual(api.post('/api/auth/login/',{'email':self.staff.email,'password':self.password},format='json').status_code,403)
        response=api.post('/api/auth/login/',{'email':self.staff.email,'password':self.password,'locked_recovery':True},format='json')
        self.assertEqual(response.status_code,202,response.data)
        self.assertNotIn('access',response.data)
        self.assertEqual(self.decision().status_code,409)

    def test_rejection_and_independent_roles(self):
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.request(action='APPROVE').status_code,403)
        self.assertEqual(self.decision(action='REQUEST').status_code,403)
        self.assertEqual(self.decision('REJECT').status_code,302)
        self.staff.refresh_from_db(); self.assertFalse(self.staff.is_active)
        self.assertFalse(AccountSecurityLock.objects.filter(user=self.staff).exists())

    def test_unresolved_incident_and_privileged_target_blocked(self):
        self.incident.status='REVIEW_CONFIRMED'; self.incident.resolved_at=None; self.incident.save()
        self.assertEqual(self.request().status_code,409)
        self.incident.status='RESOLVED'; self.incident.resolved_at=self.clock; self.incident.save()
        self.staff.security_recovery_approver=True; self.staff.save(update_fields=['security_recovery_approver'])
        self.assertEqual(self.request().status_code,409)

    def test_stale_target_and_revoked_initiator_blocked(self):
        self.assertEqual(self.request().status_code,302)
        self.staff.crm_permissions=['orders']; self.staff.save(update_fields=['crm_permissions'])
        self.assertEqual(self.decision().status_code,409)
        self.staff.crm_permissions=['products']; self.staff.save(update_fields=['crm_permissions'])
        self.platform.is_active=False; self.platform.save(update_fields=['is_active'])
        self.assertEqual(self.decision().status_code,409)
        self.staff.refresh_from_db(); self.assertFalse(self.staff.is_active)

    def test_expiry_duplicates_and_fresh_mfa(self):
        replay = consumed_platform_otp(self, self.platform)
        last = TotpDevice.objects.get(user=self.platform).last_counter
        self.assertEqual(self.request(otp=replay).status_code,403)
        self.assertFalse(StaffAccountRestoration.objects.exists())
        self.assertEqual(TotpDevice.objects.get(user=self.platform).last_counter, last)
        self.assertEqual(self.request().status_code,302)
        self.assertEqual(self.request().status_code,409)
        StaffAccountRestoration.objects.update(requested_at=self.clock-timedelta(hours=25))
        self.assertEqual(self.decision().status_code,409)
        self.assertEqual(self.request().status_code,302)

    def test_evidence_failure_reverts_restoration(self):
        self.assertEqual(self.request().status_code,302)
        with patch('accounts.staff_restoration.StaffAccessChange.objects.create',side_effect=RuntimeError('evidence unavailable')):
            with self.assertRaises(RuntimeError):
                self.decision()
        self.staff.refresh_from_db(); self.assertFalse(self.staff.is_active)
        self.assertFalse(AccountSecurityLock.objects.filter(user=self.staff).exists())
        self.assertEqual(StaffAccountRestoration.objects.get().status,'PENDING_APPROVAL')


@override_settings(ACTION_STEP_UP_REQUIRED=False, ACTION_QUOTA_ENABLED=False, STAFF_TOTP_REQUIRED=True,
                   EMAIL_PROVIDER='smtp', EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class RestorationCredentialTests(APITestCase):
    make_user = locked_fixtures.LockedAccountRecoveryTests.make_user
    auth = locked_fixtures.LockedAccountRecoveryTests.auth
    decision = locked_fixtures.LockedAccountRecoveryTests.decision
    login = locked_fixtures.LockedAccountRecoveryTests.login
    verify = locked_fixtures.LockedAccountRecoveryTests.verify
    mailbox = locked_fixtures.LockedAccountRecoveryTests.mailbox
    lock = locked_fixtures.LockedAccountRecoveryTests.lock
    intake = locked_fixtures.LockedAccountRecoveryTests.intake
    approve = locked_fixtures.LockedAccountRecoveryTests.approve

    def setUp(self):
        locked_fixtures.LockedAccountRecoveryTests.setUp(self)

    def test_password_replacement_mandatory_before_unlock(self):
        lock=self.lock()
        lock.requires_password_reset=True; lock.save(update_fields=['requires_password_reset'])
        item=self.intake()
        self.assertEqual(self.approve(item,self.admin,'VERIFY').status_code,200)
        self.assertEqual(self.approve(item,self.approver,'APPROVE').status_code,200)
        login=self.login(True)
        result=self.verify(login.data['challenge'],replacement_start=True)
        self.assertEqual(result.status_code,202,result.data)
        new=self.verify(result.data['challenge'],self.mailbox(),replacement_email=True)
        self.assertEqual(new.status_code,202,new.data)
        self.assertTrue(new.data['replacement_password_required'])
        otp=pyotp.TOTP(new.data['setup_key']).now()
        self.assertEqual(self.verify(new.data['challenge'],otp,replacement_totp=True).status_code,400)
        self.assertEqual(self.verify(new.data['challenge'],pyotp.TOTP(new.data['setup_key']).now(),replacement_totp=True,new_password='TestPassword123!').status_code,400)
        lock.refresh_from_db(); self.assertIsNone(lock.authenticator_reset_at)
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=lock).status_code,409)
        new_password='Fresh-Staff-Password!7392'
        done=self.verify(new.data['challenge'],pyotp.TOTP(new.data['setup_key']).now(),replacement_totp=True,new_password=new_password)
        self.assertEqual(done.status_code,202,done.data)
        self.assertNotIn('access',done.data)
        self.target.refresh_from_db(); lock.refresh_from_db()
        self.assertTrue(self.target.check_password(new_password))
        self.assertFalse(self.target.check_password('TestPassword123!'))
        self.assertIsNotNone(self.target.security_locked_at)
        self.assertIsNotNone(lock.authenticator_reset_at)
        self.assertEqual(self.decision(self.admin,'REQUEST_UNLOCK',item=lock).status_code,200)
        lock.refresh_from_db()
        self.assertEqual(self.decision(self.approver,'APPROVE_UNLOCK',item=lock).status_code,200)
        self.target.refresh_from_db(); self.assertIsNone(self.target.security_locked_at)
