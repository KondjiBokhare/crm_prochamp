from datetime import datetime, timezone, timedelta
from unittest import TestCase
from crm.security_alert_rules import RULES, window_start


class SecurityAlertRulesTests(TestCase):
    def test_fixed_utc_window(self):
        instant = datetime(2026, 12, 3, 5, 44, 59, tzinfo=timezone(timedelta(hours=5, minutes=30)))
        self.assertEqual(window_start(instant), datetime(2026, 12, 3, 0, 0, tzinfo=timezone.utc))
        self.assertEqual(window_start(instant + timedelta(seconds=1)), datetime(2026, 12, 3, 0, 15, tzinfo=timezone.utc))
        with self.assertRaises(ValueError):
            window_start(datetime(2026, 12, 3))

    def test_server_owned_thresholds(self):
        self.assertEqual(RULES['AUDIT_INTEGRITY_FAILED'], (1, 'CRITICAL'))
        self.assertEqual(RULES['ACTION_MFA_INVALID'], (3, 'HIGH'))
        self.assertEqual(RULES['PERMISSION_DENIED'], (5, 'HIGH'))
        self.assertEqual(RULES['ACTION_QUOTA_DENIED'], (3, 'MEDIUM'))
