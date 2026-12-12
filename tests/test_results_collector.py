import unittest
from unittest.mock import MagicMock, call, patch

from scripts.collect_results import collect_results, _score


class FinalResultCollectorTests(unittest.TestCase):
    def setUp(self):
        # Isole les tests de l'état réel du quota (data/api_quota_state.json) : une pause active
        # en production ne doit jamais faire échouer la suite, et les tests n'écrivent pas ce fichier.
        for name, kwargs in (
            ("_load_quota_state", {"return_value": {"consecutive_429": 0}}),
            ("_clear_quota_limit", {}),
            ("_record_quota_limit", {}),
        ):
            patcher = patch(f"scripts.collect_results.{name}", **kwargs)
            patcher.start()
            self.addCleanup(patcher.stop)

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
        cursor.fetchall.side_effect = [[(123, "Home Club", "Away Club", None, None)], []]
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
        insert_call = next(item for item in cursor.execute.call_args_list
                           if "INSERT INTO public.bpi_match_results" in item.args[0])
        self.assertIn("ON CONFLICT (fixture_id) DO NOTHING", insert_call.args[0])
        self.assertEqual(insert_call.args[1][0:3], (123, 91, 87))

    @patch("scripts.collect_results.get_recent_finished_matches")
    @patch("scripts.collect_results.psycopg.connect")
    def test_text_finished_status_is_saved(self, connect, get_finished):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.side_effect = [[(123, "Home Club", "Away Club", None, None)], []]
        get_finished.return_value = [{"id": 123, "sport": "basketball", "home": {"name": "Home Club"}, "away": {"name": "Away Club"}, "status": "finished", "homeScore": {"current": 91}, "awayScore": {"current": 87}}]
        self.assertEqual(collect_results("api-key", "postgresql://test"), (1, 0))

    @patch("scripts.collect_results.get_recent_finished_matches")
    @patch("scripts.collect_results.psycopg.connect")
    def test_unmatched_finished_fixture_is_persisted_for_retry(self, connect, get_finished):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.side_effect = [[(123, "Home Club", "Away Club", None, None)], []]
        get_finished.return_value = [{
            "id": 456, "sport": "basketball",
            "home": {"name": "Unknown Home"}, "away": {"name": "Unknown Away"},
            "status": "finished", "homeScore": {"current": 91}, "awayScore": {"current": 87},
        }]

        saved, skipped = collect_results("api-key", "postgresql://test")

        self.assertEqual((saved, skipped), (0, 1))
        queue_calls = [
            call for call in cursor.execute.call_args_list
            if "INSERT INTO public.bpi_unmatched_provider_results" in call.args[0]
        ]
        self.assertEqual(len(queue_calls), 1)
        self.assertEqual(queue_calls[0].args[1][0], 456)

    @patch("scripts.collect_results.get_recent_finished_matches")
    @patch("scripts.collect_results.psycopg.connect")
    def test_changed_verified_score_is_queued_not_overwritten(self, connect, get_finished):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.side_effect = [[(123, "Home Club", "Away Club", None, None)], []]
        cursor.fetchone.side_effect = [None, (91, 87)]
        get_finished.return_value = [{
            "id": 123, "sport": "basketball",
            "home": {"name": "Home Club"}, "away": {"name": "Away Club"},
            "status": "finished", "homeScore": {"current": 92}, "awayScore": {"current": 87},
        }]

        saved, skipped = collect_results("api-key", "postgresql://test")

        self.assertEqual((saved, skipped), (0, 0))
        correction_calls = [
            call for call in cursor.execute.call_args_list
            if "INSERT INTO public.bpi_result_correction_candidates" in call.args[0]
        ]
        self.assertEqual(len(correction_calls), 1)
        self.assertEqual(correction_calls[0].args[1][0:5], (123, 91, 87, 92, 87))
        self.assertTrue(any("UPDATE public.bpi_unmatched_provider_results" in call.args[0]
                            for call in cursor.execute.call_args_list))

    @patch("scripts.collect_results.get_recent_finished_matches")
    @patch("scripts.collect_results.psycopg.connect")
    def test_team_mismatch_is_not_saved(self, connect, get_finished):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchall.side_effect = [[(123, "Home Club", "Away Club", None, None)], []]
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
        self.assertTrue(any("INSERT INTO public.bpi_unmatched_provider_results" in item.args[0]
                            for item in cursor.execute.call_args_list))


if __name__ == "__main__":
    unittest.main()
