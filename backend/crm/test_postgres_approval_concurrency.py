"""Real PostgreSQL transaction tests. Skipped on SQLite, never production data."""
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from unittest import skipUnless
from unittest.mock import patch
import uuid

import pyotp
from django.core.cache import cache
from django.db import close_old_connections, connection, connections
from django.test import TransactionTestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.action_mfa import require_action_mfa
from accounts.mfa_service import cipher
from accounts.models import Organization, TotpDevice, User
from accounts.views import issue_session_tokens
from .models import ApprovalActionReceipt, AuditLog, BusinessApprovalRequest as Approval, Category


@skipUnless(connection.vendor == 'postgresql', 'Requires real PostgreSQL row locks')
@override_settings(CATEGORY_CREATE_APPROVAL_REQUIRED=True, ACTION_QUOTA_ENABLED=False,
                   STAFF_TOTP_REQUIRED=True, ACTION_STEP_UP_REQUIRED=True)
class PostgresApprovalConcurrencyTests(TransactionTestCase):
    url = '/api/crm/approvals/categories/'

    def setUp(self):
        cache.clear()
        self.org = Organization.objects.create(name='Concurrency tenant')

    def actor(self, name, stage):
        user = User.objects.create_user(email=f'{name}@example.com', organization=self.org,
            role='OPERATIONS', crm_permissions=['categories'], approval_authorities={'categories': stage})
        secret = pyotp.random_base32()
        TotpDevice.objects.create(user=user, confirmed_at=timezone.now(),
            encrypted_secret=cipher().encrypt(secret.encode()).decode())
        token, _ = issue_session_tokens(user, mfa_verified=True)
        return token, secret

    def post(self, actor, url, data, key):
        token, secret = actor
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION='Bearer ' + token)
        return client.post(url, data, format='json', HTTP_X_ACTION_OTP=pyotp.TOTP(secret).now(),
                           HTTP_IDEMPOTENCY_KEY=str(key))

    def race(self, calls):
        # Force both requests to reach the action-MFA boundary before either
        # proceeds. Real MFA, row locking, receipt and business code run normally.
        barrier = Barrier(2, timeout=15)

        def synchronized_mfa(*args, **kwargs):
            barrier.wait()
            return require_action_mfa(*args, **kwargs)

        def worker(call):
            close_old_connections()
            try:
                with connection.cursor() as cursor:
                    cursor.execute("SET lock_timeout = '10s'")
                    cursor.execute("SET statement_timeout = '30s'")
                return self.post(*call).status_code
            finally:
                connections.close_all()

        with patch('crm.business_approvals.require_action_mfa', side_effect=synchronized_mfa):
            with ThreadPoolExecutor(max_workers=2) as pool:
                futures = [pool.submit(worker, call) for call in calls]
                return sorted(future.result(timeout=45) for future in futures)

    def test_two_makers_cannot_submit_same_pending_category(self):
        actors = [self.actor('maker-a', 'MAKER'), self.actor('maker-b', 'MAKER')]
        calls = [(actor, self.url, {'payload': {'name': name}, 'reason': 'Concurrent test'}, uuid.uuid4())
                 for actor, name in zip(actors, ['GPU', 'gpu'])]
        self.assertEqual(self.race(calls), [201, 409])
        self.assertEqual(Approval.objects.count(), 1)
        self.assertEqual(ApprovalActionReceipt.objects.count(), 1)
        self.assertEqual(AuditLog.objects.filter(entity_type='BusinessApprovalRequest').count(), 1)
        self.assertFalse(Category.objects.exists())

    def test_two_approvers_cannot_apply_same_verified_request_twice(self):
        maker = self.actor('maker', 'MAKER')
        reviewer = self.actor('reviewer', 'REVIEWER')
        approvers = [self.actor('approver-a', 'APPROVER'), self.actor('approver-b', 'APPROVER')]
        created = self.post(maker, self.url, {'payload': {'name': 'GPU'}, 'reason': 'Catalog'}, uuid.uuid4())
        self.assertEqual(created.status_code, 201, created.data)
        url = f'{self.url}{created.data["id"]}/decision/'
        verified = self.post(reviewer, url, {'decision': 'verify', 'note': 'Verified'}, uuid.uuid4())
        self.assertEqual(verified.status_code, 200, verified.data)
        calls = [(actor, url, {'decision': 'approve', 'note': 'Approved'}, uuid.uuid4()) for actor in approvers]
        self.assertEqual(self.race(calls), [200, 409])
        self.assertEqual(Approval.objects.get().status, Approval.Status.APPLIED)
        self.assertEqual(Category.objects.count(), 1)
        self.assertEqual(ApprovalActionReceipt.objects.count(), 3)
        self.assertEqual(AuditLog.objects.filter(entity_type='BusinessApprovalRequest').count(), 3)
        self.assertEqual(AuditLog.objects.filter(entity_type='Category').count(), 1)
