import os
import unittest
from datetime import datetime, timezone

os.environ.setdefault("GITHUB_REPOSITORY", "owner/repo")
os.environ.setdefault("GITHUB_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_BOT_TOKEN", "test-token")
os.environ.setdefault("TELEGRAM_CHAT_ID", "test-chat")

from scripts.health_watchdog import quota_cooldown_issue


class HealthWatchdogQuotaTests(unittest.TestCase):
    def test_active_quota_cooldown_is_reported(self):
        now = datetime(2026, 12, 11, 13, 0, tzinfo=timezone.utc)
        state = {
            "consecutive_429": 3,
            "retry_after_utc": "2026-12-11T13:46:03.895723+00:00",
        }
        issue = quota_cooldown_issue(state, now)
        self.assertIsNotNone(issue)
        self.assertIn("suspendu", issue)
        self.assertIn("429 consécutifs=3", issue)

    def test_expired_quota_cooldown_is_not_reported(self):
        now = datetime(2026, 12, 11, 14, 0, tzinfo=timezone.utc)
        state = {"consecutive_429": 3, "retry_after_utc": "2026-12-11T13:46:03+00:00"}
        self.assertIsNone(quota_cooldown_issue(state, now))

    def test_missing_quota_cooldown_is_not_reported(self):
        now = datetime(2026, 12, 11, 13, 0, tzinfo=timezone.utc)
        self.assertIsNone(quota_cooldown_issue({}, now))

    def test_malformed_quota_timestamp_is_reported(self):
        now = datetime(2026, 12, 11, 13, 0, tzinfo=timezone.utc)
        issue = quota_cooldown_issue({"retry_after_utc": "not-a-date"}, now)
        self.assertEqual(issue, "État de quota illisible")


if __name__ == "__main__":
    unittest.main()
