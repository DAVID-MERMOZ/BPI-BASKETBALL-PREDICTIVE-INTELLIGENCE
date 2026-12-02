import unittest
from bpi_elo import calculate_elo_ratings


class EloTests(unittest.TestCase):
    def test_unverified_results_are_never_used(self):
        out = calculate_elo_ratings([{
            "played_at": "2026-01-01T00:00:00Z", "league_id": "L",
            "home_team_id": "A", "away_team_id": "B",
            "home_score": 90, "away_score": 80, "verified": False,
        }])
        self.assertEqual(out["eligible_verified_matches"], 0)
        self.assertEqual(out["ratings_by_league"], {})

    def test_chronological_pre_match_ratings_and_league_isolation(self):
        rows = [
            {"fixture_id": 2, "played_at": "2026-01-02T00:00:00Z",
             "league_id": "L1", "home_team_id": "A", "away_team_id": "B",
             "home_score": 80, "away_score": 70, "verified": True},
            {"fixture_id": 1, "played_at": "2026-01-01T00:00:00Z",
             "league_id": "L1", "home_team_id": "A", "away_team_id": "B",
             "home_score": 70, "away_score": 80, "verified": True},
            {"fixture_id": 3, "played_at": "2026-01-03T00:00:00Z",
             "league_id": "L2", "home_team_id": "A", "away_team_id": "C",
             "home_score": 90, "away_score": 80, "verified": True},
        ]
        out = calculate_elo_ratings(rows)
        self.assertEqual([x["fixture_id"] for x in out["pre_match_history"]], [1, 2, 3])
        self.assertEqual(out["pre_match_history"][0]["home_elo_before"], 1500.0)
        self.assertNotEqual(out["pre_match_history"][1]["home_elo_before"], 1500.0)
        self.assertEqual(out["pre_match_history"][2]["home_elo_before"], 1500.0)
        self.assertEqual(set(out["ratings_by_league"]), {"L1", "L2"})

    def test_invalid_and_same_team_rows_rejected(self):
        out = calculate_elo_ratings([{
            "played_at": "bad", "league_id": "L", "home_team_id": "A",
            "away_team_id": "A", "home_score": 1, "away_score": 0,
            "verified": True,
        }])
        self.assertEqual(out["rejected_unverified_or_invalid"], 1)


if __name__ == "__main__":
    unittest.main()
