import json
import sys
import tempfile
import types
import unittest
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


class OddsCaptureTests(unittest.TestCase):
    def setUp(self):
        self._orig = monitor_live.get_fixture_odds
        self.addCleanup(lambda: setattr(monitor_live, "get_fixture_odds", self._orig))

    def test_access_denied_is_recorded_not_raised(self):
        def refuse(fixture_id, api_key):
            raise monitor_live.OddsError("Accès aux cotes refusé (HTTP 403)")
        monitor_live.get_fixture_odds = refuse
        snap = monitor_live._capture_odds(123, "k")
        self.assertEqual(snap["status"], "ODDS_UNAVAILABLE")
        self.assertIn("403", snap["reason"])

    def test_live_two_way_market_is_captured_with_fair_probabilities(self):
        markets = [{"key": "moneyline", "live": True, "suspended": False, "choices": [
            {"name": "home", "decimal": 1.50}, {"name": "away", "decimal": 2.60}]}]
        monitor_live.get_fixture_odds = lambda fixture_id, api_key: markets
        snap = monitor_live._capture_odds(123, "k")
        self.assertEqual(snap["status"], "COMPARISON_ONLY")
        fair = [o["fair_probability"] for o in snap["usable_markets"][0]["outcomes"]]
        self.assertAlmostEqual(sum(fair), 1.0)
        self.assertEqual(snap["raw_two_way_markets"][0]["key"], "moneyline")

    def test_non_live_market_keeps_raw_copy_for_structure_discovery(self):
        markets = [{"key": "winner", "live": False, "choices": [
            {"name": "home", "decimal": 1.4}, {"name": "away", "decimal": 2.9}]}]
        monitor_live.get_fixture_odds = lambda fixture_id, api_key: markets
        snap = monitor_live._capture_odds(123, "k")
        self.assertEqual(snap["status"], "NO_SIGNAL")
        self.assertEqual(len(snap["raw_two_way_markets"]), 1)


if __name__ == "__main__":
    unittest.main()
