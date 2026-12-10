import unittest
from unittest.mock import patch

import bpi_live_data

from bpi_live_data import is_finished, is_halftime, status_label


class StatusNormalizationTests(unittest.TestCase):
    def test_string_status(self):
        match = {"status": "Halftime"}
        self.assertTrue(is_halftime(match))
        self.assertIn("Halftime", status_label(match))

    def test_status_dictionary(self):
        match = {"status": {"description": "Half Time", "type": "break"}}
        self.assertTrue(is_halftime(match))
        self.assertIn("Half Time", status_label(match))

    def test_status_list(self):
        match = {"status": ["Q2", "Half Time"]}
        self.assertTrue(is_halftime(match))

    def test_explicit_non_halftime_status(self):
        self.assertFalse(is_halftime({"status": "3rd Quarter"}))

    def test_missing_or_non_dictionary_match_is_safe(self):
        self.assertFalse(is_halftime(None))
        self.assertFalse(is_halftime("Halftime"))
        self.assertEqual(status_label(None), "statut non renseigné")

    def test_finished_status_can_be_normalized(self):
        self.assertIn("finished", status_label({"status": {"type": "finished"}}).casefold())
        self.assertTrue(is_finished({"status": {"type": "finished"}}))
        self.assertTrue(is_finished({"status": "finished"}))
        self.assertTrue(is_finished({"status": ["Q4", "finished"]}))

    def test_negated_finished_status_is_rejected(self):
        self.assertFalse(is_finished({"status": "not finished"}))
        self.assertFalse(is_finished({"status": "unfinished"}))

    @patch("bpi_live_data._get")
    def test_unfinished_is_not_returned_as_finished(self, mocked_get):
        mocked_get.return_value = {"data": [
            {"status": {"type": "finished"}, "id": 1},
            {"status": {"type": "unfinished"}, "id": 2},
        ]}
        results = bpi_live_data.get_recent_finished_matches("fake-key")
        self.assertEqual([match["id"] for match in results], [1])


if __name__ == "__main__":
    unittest.main()
