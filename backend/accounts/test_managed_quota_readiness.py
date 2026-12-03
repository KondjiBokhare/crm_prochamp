from unittest import TestCase
from unittest.mock import Mock

from accounts.managed_quota_readiness import managed_store_findings, probe_managed_quota


class ManagedQuotaReadinessTests(TestCase):
    quota = 'rediss://default:example@example.upstash.io:6379'
    cache = 'redis://private-cache:6379/1'
    info = {'maxmemory_policy': 'noeviction', 'evicted_keys': 0}
    cache_info = {'run_id': 'cache'}

    def findings(self, **kw):
        params = dict(quota_url=self.quota, cache_url=self.cache,
                      quota_info=self.info, cache_info=self.cache_info)
        params.update(kw)
        return managed_store_findings(**params)

    def test_provider_metadata_absence_is_explicit_advisory(self):
        errors, warnings = self.findings()
        self.assertFalse(errors)
        self.assertTrue(any('not proof of restart durability' in w for w in warnings))

    def test_insecure_or_non_provider_urls_block(self):
        for url in (self.quota.replace('rediss:', 'redis:'), self.quota + '?ssl_cert_reqs=none',
                    self.quota.replace('example.upstash.io', 'upstash.io.example.com'),
                    self.quota + '/1', self.quota.replace('default:example@', ''),
                    self.quota.replace(':6379', ':6380')):
            with self.subTest(url=url):
                self.assertTrue(self.findings(quota_url=url)[0])

    def test_cache_aliases_and_provider_endpoints_rejected(self):
        for url in (self.quota + '/0', 'rediss://default:example@other.upstash.io:6379'):
            self.assertTrue(self.findings(cache_url=url)[0])
        self.assertTrue(self.findings(cache_info={})[0])
        self.assertTrue(self.findings(quota_info={**self.info, 'run_id': 'cache'})[0])

    def test_eviction_and_loading_fail_closed(self):
        for info in ({'evicted_keys': 0}, {**self.info, 'loading': 1},
                     {**self.info, 'evicted_keys': 1}, {'maxmemory_policy': 'noeviction'},
                     {**self.info, 'maxmemory_policy': 'allkeys-lru'}):
            self.assertTrue(self.findings(quota_info=info)[0])

    def test_local_probe_explicitly_warns_isolation_not_verified(self):
        errors, warnings = self.findings(cache_url=None, cache_info={'run_id': 'non-redis-cache'})
        self.assertFalse(errors)
        self.assertTrue(any('repeat readiness on Render' in w for w in warnings))

    def client(self):
        client = Mock()
        client.eval.side_effect = [[1, 2, 2, 0], [0, 2, 2, 4000], [1, 2, 0, 0],
                                   [1, 3, 1, 0], [0, 3, 1, 4000], [1, 1, 1, 0], [1, 2, 2, 0], [0, 2, 2, 4000]]
        client.pttl.return_value = 4500
        client.exists.return_value = 0
        return client

    def test_probe_uses_exact_script_and_unique_scoped_keys(self):
        client, cache = self.client(), Mock()
        cache.exists.return_value = 0
        probe_managed_quota(client, 'actual-script', cache=cache)
        self.assertEqual(client.eval.call_count, 8)
        keys = client.delete.call_args.args
        self.assertEqual(len(keys), 3)
        self.assertTrue(all(k.startswith('techgear:readiness:{') for k in keys))
        self.assertEqual(len({k.split('}')[0] for k in keys}), 1)
        for call in client.eval.call_args_list:
            self.assertEqual(call.args[:2], ('actual-script', 2))
            self.assertTrue(set(call.args[2:4]).issubset(keys))
        cache.exists.assert_called_once_with(*keys)
        cache.delete.assert_not_called()

    def test_quota_denial_must_not_be_fake_success(self):
        client = self.client()
        client.eval.side_effect = [[1, 2, 2, 0], [1, 3, 3, 0]]
        with self.assertRaises(ValueError):
            probe_managed_quota(client, 'script')
        client.delete.assert_called_once()

    def test_missing_ttl_and_shared_key_are_blocking(self):
        client = self.client()
        client.pttl.return_value = -1
        with self.assertRaises(ValueError):
            probe_managed_quota(client, 'script')
        client.delete.assert_called_once()
        client, cache = self.client(), Mock()
        cache.exists.return_value = 1
        with self.assertRaises(ValueError):
            probe_managed_quota(client, 'script', cache=cache)
        client.delete.assert_called_once()

    def test_malformed_results_and_failed_expiry_rejected(self):
        from unittest.mock import patch
        client = self.client()
        client.eval.side_effect = [['1', 2, 2, 0]]
        with self.assertRaises(ValueError):
            probe_managed_quota(client, 'script')
        client = self.client()
        client.exists.return_value = 3
        with patch('accounts.managed_quota_readiness.time.monotonic', side_effect=[0, 10]):
            with self.assertRaises(ValueError):
                probe_managed_quota(client, 'script')
        client.delete.assert_called_once()

    def test_concurrent_over_admission_blocks(self):
        client = self.client()
        client.eval.side_effect = [[1, 2, 2, 0], [0, 2, 2, 4000], [1, 2, 0, 0],
                                   [1, 3, 1, 0], [0, 3, 1, 4000], [1, 1, 1, 0],
                                   [1, 2, 2, 0], [1, 3, 3, 0]]
        with self.assertRaises(ValueError):
            probe_managed_quota(client, 'script')
        client.delete.assert_called_once()
