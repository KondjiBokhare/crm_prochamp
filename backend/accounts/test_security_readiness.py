from unittest import TestCase

from accounts.security_readiness import quota_store_findings


class QuotaStoreReadinessTests(TestCase):
    def setUp(self):
        self.quota = {'run_id': 'quota', 'maxmemory_policy': 'noeviction', 'loading': 0, 'aof_enabled': 1, 'evicted_keys': 0}
        self.cache = {'run_id': 'cache'}

    def test_dedicated_noeviction_store(self):
        self.assertEqual(quota_store_findings(self.quota, self.cache), ([], []))

    def test_same_server_even_with_different_database(self):
        self.assertTrue(quota_store_findings(self.quota, {'run_id': 'quota'})[0])

    def test_unknown_identity_blocks(self):
        self.assertTrue(quota_store_findings(self.quota, {})[0])

    def test_evicting_store_blocks(self):
        self.assertTrue(quota_store_findings({**self.quota, 'maxmemory_policy': 'allkeys-lru'}, self.cache)[0])

    def test_loading_store_blocks(self):
        self.assertTrue(quota_store_findings({**self.quota, 'loading': 1}, self.cache)[0])

    def test_missing_policy_and_readiness_block(self):
        self.assertEqual(len(quota_store_findings({'run_id': 'quota'}, self.cache)[0]), 2)

    def test_missing_persistence_and_evictions_are_advisories(self):
        errors, warnings = quota_store_findings({**self.quota, 'aof_enabled': 0, 'evicted_keys': 3}, self.cache)
        self.assertEqual(errors, [])
        self.assertEqual(len(warnings), 2)
