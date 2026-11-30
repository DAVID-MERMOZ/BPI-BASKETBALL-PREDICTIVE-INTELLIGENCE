import unittest
from unittest.mock import MagicMock, patch

from bpi_postgres import MODEL_VERSION, prediction_key, save_live_prediction


class PostgresPersistenceTests(unittest.TestCase):
    def test_prediction_key_is_stable_and_versioned(self):
        self.assertEqual(
            prediction_key(12345),
            f"datasportsapi:basketball:12345:halftime:{MODEL_VERSION}",
        )

    def test_missing_database_url_fails_closed(self):
        with patch.dict("os.environ", {}, clear=True):
            with self.assertRaisesRegex(RuntimeError, "DATABASE_URL"):
                save_live_prediction(
                    12345, "League", "Home", "Away", 40, 38,
                    {"home": {}, "away": {}}, {"home_win": 50},
                )

    @patch("bpi_postgres.psycopg.connect")
    def test_prediction_is_inserted_without_overwriting(self, connect):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchone.return_value = ("new-id",)

        inserted = save_live_prediction(
            12345, "League", "Home", "Away", 40, 38,
            {"home": {"fga": 30}, "away": {"fga": 31}},
            {"home_win": 51.2},
            database_url="postgresql://test",
        )

        self.assertTrue(inserted)
        self.assertIn("ON CONFLICT DO NOTHING", cursor.execute.call_args.args[0])
        self.assertEqual(cursor.execute.call_args.args[1][0], prediction_key(12345))
        self.assertEqual(cursor.execute.call_args.args[1][2], "live_monitor")

    @patch("bpi_postgres.psycopg.connect")
    def test_existing_prediction_is_reported_as_not_inserted(self, connect):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchone.return_value = None

        inserted = save_live_prediction(
            12345, "League", "Home", "Away", 40, 38,
            {"home": {}, "away": {}}, {"home_win": 50},
            database_url="postgresql://test",
        )

        self.assertFalse(inserted)

    @patch("bpi_postgres.psycopg.connect")
    def test_streamlit_source_is_supported(self, connect):
        connection = MagicMock()
        cursor = MagicMock()
        connect.return_value.__enter__.return_value = connection
        connection.cursor.return_value.__enter__.return_value = cursor
        cursor.fetchone.return_value = ("new-id",)

        inserted = save_live_prediction(
            54321, "League", "Home", "Away", 42, 39,
            {"home": {}, "away": {}}, {"home_win": 52},
            database_url="postgresql://test", source="streamlit",
        )

        self.assertTrue(inserted)
        self.assertEqual(cursor.execute.call_args.args[1][2], "streamlit")

    def test_invalid_source_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Source"):
            save_live_prediction(
                54321, "League", "Home", "Away", 42, 39,
                {"home": {}, "away": {}}, {"home_win": 52},
                database_url="postgresql://test", source="unknown",
            )


if __name__ == "__main__":
    unittest.main()
