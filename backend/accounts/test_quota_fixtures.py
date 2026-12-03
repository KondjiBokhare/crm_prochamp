"""Isolate real Redis budgets for independent platform login test fixtures."""
from uuid import uuid4

from django.conf import settings
from django.test import override_settings

from .action_quotas import redis_client


def isolate_platform_login_budget(test_case):
    prefix = f"techgear:platform-fixture-test:{uuid4().hex}"
    config = override_settings(ACTION_QUOTA_KEY_PREFIX=prefix)
    config.enable()
    test_case.addCleanup(config.disable)
    client = redis_client(settings.ACTION_QUOTA_REDIS_URL)

    def remove_test_keys():
        keys = list(client.scan_iter(match=f"{prefix}:*"))
        if keys:
            client.delete(*keys)

    test_case.addCleanup(remove_test_keys)
