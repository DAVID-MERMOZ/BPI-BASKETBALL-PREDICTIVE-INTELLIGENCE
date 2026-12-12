import json
import sys
import tempfile
import types
import unittest
from datetime import datetime, timedelta
from pathlib import Path

# monitor_live importe psycopg au niveau du module ; ce test ne touche pas la base.
_stubbed = False
try:
    import psycopg  # noqa: F401
except ModuleNotFoundError:
    sys.modules["psycopg"] = types.SimpleNamespace(Error=Exception)
    _stubbed = True

from scripts import monitor_live

if _stubbed:
    # Ne pas polluer les autres tests qui patchent le vrai module psycopg.
    del sys.modules["psycopg"]


class QuotaStateTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self._original = monitor_live.QUOTA_STATE_PATH
        monitor_live.QUOTA_STATE_PATH = Path(self._tmp.name) / "api_quota_state.json"
        self.addCleanup(lambda: setattr(monitor_live, "QUOTA_STATE_PATH", self._original))

    def test_saved_state_is_valid_json_with_real_newline(self):
        monitor_live._save_quota_state({"consecutive_429": 2})
        raw = monitor_live.QUOTA_STATE_PATH.read_text(encoding="utf-8")
        self.assertTrue(raw.endswith("}\n"))
        self.assertNotIn("\\n", raw)
        self.assertEqual(json.loads(raw)["consecutive_429"], 2)

    def test_cooldown_survives_a_reload(self):
        state = {"consecutive_429": 0}
        monitor_live._record_quota_limit(state)
        reloaded = monitor_live._load_quota_state()
        self.assertEqual(reloaded["consecutive_429"], 1)
        self.assertTrue(monitor_live._quota_cooldown_active(reloaded))

    def test_server_retry_after_extends_but_never_shortens_the_pause(self):
        state = {"consecutive_429": 0}
        monitor_live._record_quota_limit(state, retry_after=3 * 3600)
        wait = datetime.fromisoformat(state["retry_after_utc"]) - monitor_live._utc_now()
        self.assertGreater(wait, timedelta(hours=2, minutes=50))
        short = {"consecutive_429": 0}
        monitor_live._record_quota_limit(short, retry_after=60)
        wait = datetime.fromisoformat(short["retry_after_utc"]) - monitor_live._utc_now()
        self.assertGreater(wait, timedelta(minutes=29))

    def test_rate_limit_headers_are_parsed_and_junk_ignored(self):
        from bpi_live_data import _rate_limit_info
        info = _rate_limit_info({"RateLimit-Limit": "20", "RateLimit-Remaining": "3", "Retry-After": "abc"})
        self.assertEqual(info, {"limit": 20, "remaining": 3})


class TelegramMessageTests(unittest.TestCase):
    def _result(self, **extra):
        base = {
            "total_mean": 160.0, "home_mean": 82.0, "away_mean": 78.0,
            "home_win": 60.0, "away_win": 37.0, "total_p10": 148, "total_p90": 172,
        }
        base.update(extra)
        return base

    def test_message_includes_overtime_probabilities_when_available(self):
        msg = monitor_live._prediction_message(
            {}, "A", "B", 45, 42, {}, {},
            self._result(home_win_with_ot=61.5, away_win_with_ot=38.5), [],
        )
        self.assertIn("Avec prolongations simulées : 61.5% – 38.5%", msg)

    def test_message_still_works_without_overtime_fields(self):
        msg = monitor_live._prediction_message({}, "A", "B", 45, 42, {}, {}, self._result(), [])
        self.assertNotIn("prolongations", msg)


if __name__ == "__main__":
    unittest.main()
