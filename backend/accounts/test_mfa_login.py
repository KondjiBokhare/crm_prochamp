from datetime import timedelta
import pyotp
from django.core.cache import cache
from django.core import mail
import re
from unittest.mock import patch
from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase
from .models import AccountRecoveryRequest, Organization, AuthSession, MfaLoginChallenge, MfaRecoveryCode, TotpDevice, User


@override_settings(STAFF_TOTP_REQUIRED=True, ACTION_QUOTA_ENABLED=False, EMAIL_PROVIDER="smtp", EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class MfaLoginTests(APITestCase):
    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Recovery test tenant')
        self.user = User.objects.create_user(email='mfa@example.com', password='StrongTest@123', role='SALES', organization=self.org)

    def login(self):
        return self.client.post('/api/auth/login/', {'email': self.user.email, 'password': 'StrongTest@123'}, format='json')

    def verify(self, data, code, **options):
        return self.client.post('/api/auth/mfa/verify/', {'challenge': data['challenge'], 'code': code, **options}, format='json')

    def email_code(self):
        return re.search(r"setup code is: (\d{6})", mail.outbox[-1].body).group(1)

    def allow_resend(self):
        TotpDevice.objects.filter(user=self.user).update(enrollment_email_sent_at=timezone.now()-timedelta(seconds=61))

    def email_verified(self):
        first = self.login()
        self.assertEqual(first.status_code, 202, first.data)
        self.assertTrue(first.data['email_verification_required'])
        self.assertNotIn('setup_key', first.data)
        self.assertNotIn('qr_code', first.data)
        self.assertNotIn('access', first.data)
        self.assertNotIn('refresh', first.data)
        start = self.verify(first.data, self.email_code())
        self.assertEqual(start.status_code, 202, start.data)
        self.assertNotEqual(first.data['challenge'], start.data['challenge'])
        return start

    def enroll(self):
        start = self.email_verified()
        self.assertEqual(start.status_code, 202, start.data)
        self.assertNotIn('access', start.data)
        self.assertNotIn('refresh', start.data)
        self.assertTrue(start.data['enrollment_required'])
        secret = start.data['setup_key']
        code = pyotp.TOTP(secret).now()
        done = self.verify(start.data, code)
        self.assertEqual(done.status_code, 200, done.data)
        return start.data, done.data, code

    def test_enrollment_encrypted_and_tokens_only_after_verification(self):
        start, done, code = self.enroll()
        device = TotpDevice.objects.get(user=self.user)
        self.assertNotIn(start['setup_key'], device.encrypted_secret)
        self.assertIsNotNone(device.confirmed_at)
        self.assertIsNotNone(AuthSession.objects.get(user=self.user).mfa_verified_at)
        self.assertEqual(self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer ' + done['access']).status_code, 200)
        self.assertEqual(self.verify(start, code).status_code, 401)

    def test_subsequent_login_hides_secret_and_blocks_otp_replay(self):
        _, _, code = self.enroll()
        next_login = self.login()
        self.assertEqual(next_login.status_code, 202)
        self.assertFalse(next_login.data['enrollment_required'])
        self.assertNotIn('setup_key', next_login.data)
        self.assertNotIn('qr_code', next_login.data)
        self.assertEqual(self.verify(next_login.data, code).status_code, 401)

    def test_attempt_limit_survives_new_challenges(self):
        start = self.login().data
        for _ in range(4):
            self.assertEqual(self.verify(start, 'abcdef').status_code, 401)
        self.allow_resend()
        start = self.login().data
        self.assertEqual(self.verify(start, 'abcdef').status_code, 401)
        self.assertEqual(self.verify(start, 'abcdef').status_code, 429)
        self.assertEqual(self.login().status_code, 429)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())

    def test_expired_and_replaced_challenges_rejected(self):
        first = self.email_verified().data
        self.allow_resend()
        second = self.email_verified().data
        code = pyotp.TOTP(first['setup_key']).now()
        self.assertEqual(self.verify(first, code).status_code, 401)
        MfaLoginChallenge.objects.filter(user=self.user).update(expires_at=timezone.now()-timedelta(seconds=1))
        self.assertEqual(self.verify(second, code).status_code, 401)

    def test_password_change_invalidates_challenge(self):
        start = self.email_verified().data
        self.user.set_password('ChangedPass@123')
        self.user.save(update_fields=['password'])
        self.assertEqual(self.verify(start, pyotp.TOTP(start['setup_key']).now()).status_code, 401)

    def test_old_password_only_session_rejected_by_policy(self):
        with override_settings(STAFF_TOTP_REQUIRED=False):
            pair = self.login().data
        self.assertEqual(self.client.get('/api/auth/me/', HTTP_AUTHORIZATION='Bearer ' + pair['access']).status_code, 401)
        self.assertEqual(self.client.post('/api/auth/refresh/', {'refresh': pair['refresh']}, format='json').status_code, 401)

    @override_settings(CUSTOMER_EMAIL_OTP_REQUIRED=False)
    def test_customer_login_unchanged(self):
        self.user.role = 'CUSTOMER'
        self.user.save(update_fields=['role'])
        self.assertEqual(self.login().status_code, 200)

    def test_verified_session_refresh_and_enrolled_policy_cannot_be_disabled(self):
        _, pair, _ = self.enroll()
        result = self.client.post('/api/auth/refresh/', {'refresh': pair['refresh']}, format='json')
        self.assertEqual(result.status_code, 200, result.data)
        with override_settings(STAFF_TOTP_REQUIRED=False):
            self.assertEqual(self.login().status_code, 202)

    def test_email_proof_rotates_challenge_and_rejects_reuse(self):
        first = self.login().data
        code = self.email_code()
        self.assertNotIn('qr_code', first)
        self.assertNotIn('setup_key', first)
        self.assertEqual(mail.outbox[-1].to, [self.user.email])
        stored = MfaLoginChallenge.objects.get(user=self.user)
        self.assertNotEqual(stored.enrollment_email_digest, code)
        result = self.verify(first, code)
        self.assertEqual(result.status_code, 202)
        self.assertIn('setup_key', result.data)
        self.assertEqual(self.verify(first, code).status_code, 401)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())

    def test_email_cooldown_and_delivery_failure_fail_closed(self):
        with patch('accounts.mfa_service.deliver_enrollment_code', return_value=False):
            result = self.login()
        self.assertEqual(result.status_code, 503)
        self.assertFalse(MfaLoginChallenge.objects.filter(user=self.user).exists())
        self.assertEqual(self.login().status_code, 429)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())
        self.allow_resend()
        self.assertEqual(self.login().status_code, 202)

    def test_enrolled_login_does_not_send_email(self):
        self.enroll()
        sent = len(mail.outbox)
        result = self.login()
        self.assertEqual(result.status_code, 202)
        self.assertFalse(result.data['enrollment_required'])
        self.assertNotIn('email_verification_required', result.data)
        self.assertEqual(len(mail.outbox), sent)

    def test_email_change_invalidates_enrollment_challenge(self):
        first = self.email_verified().data
        self.user.email = 'changed@example.com'
        self.user.save(update_fields=['email'])
        self.assertEqual(self.verify(first, pyotp.TOTP(first['setup_key']).now()).status_code, 401)

    def fresh_totp(self, secret):
        device = TotpDevice.objects.get(user=self.user)
        totp = pyotp.TOTP(secret)
        return totp.generate_otp(max(int(timezone.now().timestamp()) // totp.interval, device.last_counter + 1))

    def test_recovery_batch_is_hashed_and_only_returned_once(self):
        start, pair, _ = self.enroll()
        codes = pair['recovery_codes']
        self.assertEqual(len(codes), 10)
        self.assertEqual(len(set(codes)), 10)
        self.assertEqual(MfaRecoveryCode.objects.count(), 10)
        for raw in codes:
            self.assertRegex(raw, r'^[A-F0-9]{6}(?:-[A-F0-9]{6}){3}$')
            self.assertFalse(MfaRecoveryCode.objects.filter(code_digest=raw.replace('-', '')).exists())
        self.assertEqual(pair['user']['email'], self.user.email)
        next_login = self.login()
        self.assertTrue(next_login.data['recovery_available'])
        self.assertNotIn('recovery_codes', next_login.data)
        done = self.verify(next_login.data, self.fresh_totp(start['setup_key']))
        self.assertEqual(done.status_code, 200, done.data)
        self.assertNotIn('recovery_codes', done.data)
        refreshed = self.client.post('/api/auth/refresh/', {'refresh': done.data['refresh']}, format='json')
        self.assertEqual(refreshed.status_code, 200, refreshed.data)
        self.assertNotIn('recovery_codes', refreshed.data)

    def test_recovery_code_consumption_and_restricted_intake(self):
        _, pair, _ = self.enroll()
        code = pair['recovery_codes'][0]
        count = AuthSession.objects.count()
        response = self.verify(self.login().data, code, recovery=True)
        self.assertEqual(response.status_code, 202, response.data)
        self.assertTrue(response.data['recovery_email_required'])
        self.assertNotIn('access', response.data)
        self.assertNotIn('refresh', response.data)
        cache_directives = {directive.strip().lower()
                            for directive in response['Cache-Control'].split(',')}
        self.assertIn('no-store', cache_directives)
        self.assertIn('private', cache_directives)
        self.assertNotIn('public', cache_directives)
        self.assertEqual(MfaRecoveryCode.objects.filter(used_at__isnull=False).count(), 1)
        self.assertEqual(AuthSession.objects.count(), count)
        email = re.search(r"recovery code is: (\d{6})", mail.outbox[-1].body).group(1)
        done = self.verify(response.data, email, recovery_email=True)
        self.assertEqual(done.status_code, 202, done.data)
        self.assertTrue(done.data['recovery_request_submitted'])
        self.assertNotIn('access', done.data)
        self.assertNotIn('refresh', done.data)
        self.assertEqual(AuthSession.objects.count(), count)
        self.assertEqual(AccountRecoveryRequest.objects.get().status, 'PENDING_REVIEW')
        self.assertEqual(self.verify(response.data, email, recovery_email=True).status_code, 401)
        self.assertEqual(self.client.get('/api/auth/me/').status_code, 401)

    def test_assisted_recovery_requires_mailbox_and_grants_no_session(self):
        self.enroll()
        count = AuthSession.objects.count()
        response = self.verify(self.login().data, '', assisted=True)
        self.assertEqual(response.status_code, 202, response.data)
        self.assertTrue(response.data['recovery_email_required'])
        self.assertEqual(AccountRecoveryRequest.objects.get().method, 'ASSISTED')
        self.assertEqual(AccountRecoveryRequest.objects.get().status, 'PENDING_EMAIL')
        self.assertEqual(MfaRecoveryCode.objects.filter(used_at__isnull=True).count(), 10)
        email = re.search(r"recovery code is: (\d{6})", mail.outbox[-1].body).group(1)
        wrong = '000000' if email != '000000' else '000001'
        self.assertEqual(self.verify(response.data, wrong, recovery_email=True).status_code, 401)
        result = self.verify(response.data, email, recovery_email=True)
        self.assertTrue(result.data['recovery_request_submitted'])
        self.assertNotIn('access', result.data)
        self.assertEqual(AuthSession.objects.count(), count)

    def test_recovery_delivery_failure_does_not_consume_code(self):
        _, pair, _ = self.enroll()
        with patch('accounts.account_recovery.deliver_recovery_email', return_value=False):
            response = self.verify(self.login().data, pair['recovery_codes'][0], recovery=True)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(AccountRecoveryRequest.objects.get().status, 'EXPIRED')
        self.assertEqual(MfaRecoveryCode.objects.filter(used_at__isnull=True).count(), 10)
        self.assertEqual(self.verify(self.login().data, pair['recovery_codes'][0], recovery=True).status_code, 429)

    def test_recovery_expiry_and_password_change(self):
        self.enroll()
        response = self.verify(self.login().data, '', assisted=True)
        email = re.search(r"recovery code is: (\d{6})", mail.outbox[-1].body).group(1)
        item = AccountRecoveryRequest.objects.get()
        item.expires_at = timezone.now() - timedelta(seconds=1)
        item.save(update_fields=['expires_at'])
        self.assertEqual(self.verify(response.data, email, recovery_email=True).status_code, 401)
        item.expires_at = timezone.now() + timedelta(minutes=5)
        item.save(update_fields=['expires_at'])
        self.user.set_password('DifferentTest@123')
        self.user.save(update_fields=['password'])
        self.assertEqual(self.verify(response.data, email, recovery_email=True).status_code, 401)

    def test_replacement_requires_totp_and_invalidates_old_codes(self):
        start, pair, _ = self.enroll()
        old = pair['recovery_codes']
        challenge = self.login().data
        self.assertEqual(self.verify(challenge, old[0], recovery=True, regenerate=True).status_code, 401)
        self.assertEqual(MfaRecoveryCode.objects.filter(used_at__isnull=True).count(), 10)
        done = self.verify(challenge, self.fresh_totp(start['setup_key']), regenerate=True)
        self.assertEqual(done.status_code, 200, done.data)
        self.assertEqual(len(done.data['recovery_codes']), 10)
        self.assertTrue(set(old).isdisjoint(done.data['recovery_codes']))
        self.assertEqual(self.verify(self.login().data, old[0], recovery=True).status_code, 401)
        self.assertEqual(self.verify(self.login().data, done.data['recovery_codes'][0], recovery=True).status_code, 202)

    def test_recovery_cannot_bypass_initial_enrollment(self):
        first = self.login().data
        self.assertEqual(self.verify(first, self.email_code(), recovery=True).status_code, 401)
        start = self.verify(first, self.email_code()).data
        self.assertEqual(self.verify(start, pyotp.TOTP(start['setup_key']).now(), recovery=True).status_code, 401)
        self.assertFalse(AuthSession.objects.filter(user=self.user).exists())
        self.assertFalse(MfaRecoveryCode.objects.exists())

    def test_recovery_code_is_account_bound_and_uses_failure_budget(self):
        _, pair, _ = self.enroll()
        other = User.objects.create_user(email='other-mfa@example.com', password='StrongTest@123', role='SALES', organization=self.org)
        from .mfa_service import cipher
        from .mfa_recovery import issue_recovery_codes
        device = TotpDevice.objects.create(user=other, encrypted_secret=cipher().encrypt(pyotp.random_base32().encode()).decode(), confirmed_at=timezone.now())
        issue_recovery_codes(device)
        other_login = self.client.post('/api/auth/login/', {'email': other.email, 'password': 'StrongTest@123'}, format='json')
        self.assertEqual(other_login.status_code, 202)
        for _ in range(5):
            self.assertEqual(self.verify(other_login.data, pair['recovery_codes'][0], recovery=True).status_code, 401)
        self.assertEqual(self.verify(other_login.data, pair['recovery_codes'][0], recovery=True).status_code, 429)
        self.assertFalse(device.recovery_codes.filter(used_at__isnull=False).exists())
        self.assertFalse(AuthSession.objects.filter(user=other).exists())
