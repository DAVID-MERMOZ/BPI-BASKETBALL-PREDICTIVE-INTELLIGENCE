import unittest
from unittest.mock import MagicMock, patch

from scripts.collect_results import collect_results, _score


class FinalResultCollectorTests(unittest.TestCase):
    def test_score_requires_nonnegative_integer(self):
        self.assertEqual(_score({"current": 88}), 88)
        self.assertIsNone(_score({"current": -1}))
        self.assertIsNone(_score({"current": 88.5}))
        self.assertIsNone(_score({"current": None}))

    @patch("scripts.collect_results.get_recent_finished_matches")
    @patch("scripts.collect_results.psycopg.connect")
    def test_only_matching_finished_basketball_result_is_inserted(self, connect, get_finished):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.return_value = [(123, "Home Club", "Away Club", None, None)]
        cursor.fetchone.return_value = (123,)
        get_finished.return_value = [{
            "id": 123,
            "sport": "basketball",
            "home": {"name": "Home Club"},
            "away": {"name": "Away Club"},
            "status": {"type": "finished"},
            "homeScore": {"current": 91},
            "awayScore": {"current": 87},
        }]

        saved, skipped = collect_results("api-key", "postgresql://test")

        self.assertEqual((saved, skipped), (1, 0))
        insert_sql = cursor.execute.call_args_list[1].args[0]
        self.assertIn("INSERT INTO public.bpi_match_results", insert_sql)
        self.assertIn("ON CONFLICT (fixture_id) DO NOTHING", insert_sql)
        self.assertEqual(cursor.execute.call_args_list[1].args[1][0:3], (123, 91, 87))

    @patch("scripts.collect_results.get_recent_finished_matches")
    @patch("scripts.collect_results.psycopg.connect")
    def test_text_finished_status_is_saved(self, connect, get_finished):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.return_value = [(123, "Home Club", "Away Club", None, None)]
        get_finished.return_value = [{"id": 123, "sport": "basketball", "home": {"name": "Home Club"}, "away": {"name": "Away Club"}, "status": "finished", "homeScore": {"current": 91}, "awayScore": {"current": 87}}]
        self.assertEqual(collect_results("api-key", "postgresql://test"), (1, 0))

    @patch("scripts.collect_results.get_recent_finished_matches")
    @patch("scripts.collect_results.psycopg.connect")
    def test_team_mismatch_is_not_saved(self, connect, get_finished):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.return_value = [(123, "Home Club", "Away Club", None, None)]
        get_finished.return_value = [{
            "id": 123,
            "sport": "basketball",
            "home": {"name": "Other Club"},
            "away": {"name": "Away Club"},
            "status": {"type": "finished"},
            "homeScore": {"current": 91},
            "awayScore": {"current": 87},
        }]

        saved, skipped = collect_results("api-key", "postgresql://test")

        self.assertEqual((saved, skipped), (0, 1))
        self.assertEqual(cursor.execute.call_count, 1)  # SELECT only


if __name__ == "__main__":
    unittest.main()
