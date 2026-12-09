import unittest
from scripts.result_match_resolver import resolve_prediction


class ResultMatchResolverTests(unittest.TestCase):
    def setUp(self):
        self.predictions = [{
            "fixture_id": 1001, "home_team": "Home Club", "away_team": "Away Club",
            "match_start_time_utc": "2026-12-08T19:00:00Z", "competition": "League A",
        }]
        self.match = {
            "id": 9001, "home": {"name": "Home Club"}, "away": {"name": "Away Club"},
            "start_time": "2026-12-08T20:00:00Z", "competition": "League A",
        }

    def test_exact_id(self):
        m = dict(self.match, id=1001)
        self.assertEqual(resolve_prediction(m, self.predictions)[0:2], (1001, "exact_id"))

    def test_fallback_different_provider_id(self):
        self.assertEqual(resolve_prediction(self.match, self.predictions)[0:2], (1001, "teams_time"))

    def test_exact_id_does_not_override_team_mismatch(self):
        m = dict(self.match, id=1001, home={"name": "Wrong Club"})
        self.assertEqual(resolve_prediction(m, self.predictions)[1], "team_mismatch")

    def test_exact_id_rejects_reversed_teams(self):
        m = dict(self.match, id=1001, home={"name": "Away Club"}, away={"name": "Home Club"})
        self.assertEqual(resolve_prediction(m, self.predictions)[1], "reversed")

    def test_reversed_teams_rejected(self):
        m = dict(self.match, home={"name": "Away Club"}, away={"name": "Home Club"})
        self.assertIsNone(resolve_prediction(m, self.predictions)[0])

    def test_time_outside_tolerance_rejected(self):
        m = dict(self.match, start_time="2026-12-09T01:00:00Z")
        self.assertIsNone(resolve_prediction(m, self.predictions)[0])

    def test_competition_conflict_rejected(self):
        m = dict(self.match, competition="Other League")
        self.assertIsNone(resolve_prediction(m, self.predictions)[0])

    def test_missing_time_rejected(self):
        m = dict(self.match)
        m.pop("start_time")
        self.assertIsNone(resolve_prediction(m, self.predictions)[0])

    def test_ambiguous_candidates_rejected(self):
        second = dict(self.predictions[0], fixture_id=1002, match_start_time_utc="2026-12-08T19:10:00Z")
        self.assertEqual(resolve_prediction(self.match, self.predictions + [second])[1], "ambiguous")


if __name__ == "__main__":
    unittest.main()
