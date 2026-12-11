import unittest

from datetime import datetime, timezone
from unittest.mock import patch

from scripts.backfill_results import _since_value, parse_final_result, run_catch_up

PRED = {"fixture_id": 1275485, "home_team": "Texas Tech Red Raiders", "away_team": "Drexel Dragons"}


def payload(**over):
    match = {
        "id": 1275485,
        "status": {"type": "finished"},
        "home": {"name": "Texas Tech Red Raiders"},
        "away": {"name": "Drexel Dragons"},
        "homeScore": {"current": 81},
        "awayScore": {"current": 70},
    }
    match.update(over)
    return {"data": match}


class BackfillParsingTests(unittest.TestCase):
    def test_finished_match_with_same_teams_is_accepted(self):
        home, away, _ = parse_final_result(payload(), PRED)
        self.assertEqual((home, away), (81, 70))

    def test_non_finished_status_is_rejected(self):
        home, _, reason = parse_final_result(payload(status={"type": "inprogress"}), PRED)
        self.assertIsNone(home)
        self.assertIn("pas finished", reason)

    def test_text_finished_status_is_accepted(self):
        home, away, _ = parse_final_result(payload(status="finished"), PRED)
        self.assertEqual((home, away), (81, 70))

    def test_not_finished_status_is_rejected(self):
        home, _, reason = parse_final_result(payload(status="not finished"), PRED)
        self.assertIsNone(home)
        self.assertIn("pas finished", reason)

    def test_team_name_mismatch_is_rejected(self):
        home, _, reason = parse_final_result(payload(away={"name": "Other Team"}), PRED)
        self.assertIsNone(home)
        self.assertIn("noms d'équipes", reason)

    def test_incomplete_score_is_rejected(self):
        home, _, reason = parse_final_result(payload(awayScore={"current": None}), PRED)
        self.assertIsNone(home)
        self.assertIn("incomplet", reason)

    def test_different_fixture_id_is_rejected(self):
        home, _, _ = parse_final_result(payload(id=999), PRED)
        self.assertIsNone(home)

    def test_unexpected_payload_is_rejected(self):
        home, _, _ = parse_final_result({"data": None}, PRED)
        self.assertIsNone(home)


@patch("scripts.backfill_results.save_attempts")
@patch("scripts.backfill_results.load_attempts", return_value={})
class CatchUpTests(unittest.TestCase):
    def test_rolling_window_overrides_fixed_date(self, _l, _s):
        now = datetime(2026, 12, 10, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(_since_value("2026-12-02", 72, now).startswith("2026-12-07T12:00"))
        self.assertEqual(_since_value("2026-12-02", None, now), "2026-12-02")

    @patch("scripts.backfill_results.backfill", side_effect=RuntimeError("boom"))
    def test_catch_up_never_raises(self, _b, _l, _s):
        self.assertEqual(run_catch_up("k", "postgresql://x"), (0, 0))

    @patch("scripts.backfill_results.backfill", return_value=(3, 1))
    def test_catch_up_uses_safe_settings(self, mock_backfill, _l, _s):
        self.assertEqual(run_catch_up("k", "postgresql://x"), (3, 1))
        kwargs = mock_backfill.call_args.kwargs
        self.assertTrue(kwargs["apply"])
        self.assertEqual((kwargs["since_hours"], kwargs["min_age_hours"], kwargs["max_quota_waits"]), (72, 3, 0))
        self.assertLessEqual(kwargs["limit"], 12)
        self.assertGreaterEqual(kwargs["pause"], 4.0)  # au plus 15 requêtes par minute

    def test_should_try_rules(self, _l, _s):
        from scripts.backfill_results import should_try
        now = datetime(2026, 12, 11, 12, 0, tzinfo=timezone.utc)
        self.assertTrue(should_try(None, now))
        recent = {"n": 1, "last": "2026-12-11T09:00:00+00:00"}
        old = {"n": 1, "last": "2026-12-11T04:00:00+00:00"}
        self.assertFalse(should_try(recent, now))
        self.assertTrue(should_try(old, now))
        self.assertFalse(should_try({"n": 4, "last": "2026-12-01T00:00:00+00:00"}, now))


if __name__ == "__main__":
    unittest.main()
