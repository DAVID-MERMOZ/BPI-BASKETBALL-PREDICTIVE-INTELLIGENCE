import unittest

from scripts.backfill_results import parse_final_result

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


if __name__ == "__main__":
    unittest.main()
