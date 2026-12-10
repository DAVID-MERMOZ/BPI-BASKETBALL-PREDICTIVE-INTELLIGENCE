from unittest import TestCase
from unittest.mock import Mock, patch

import requests

from scripts.monitor_live import _telegram_send


class TelegramDeliveryTests(TestCase):
    @patch("scripts.monitor_live.requests.post")
    def test_send_returns_receipt_and_confirms_destination(self, mock_post):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "ok": True,
            "result": {"message_id": 987, "chat": {"id": 12345, "type": "private"}},
        }
        mock_post.return_value = response

        receipt = _telegram_send("token-not-logged", "12345", "hello")

        self.assertEqual(receipt, {
            "message_id": 987,
            "chat_matches_config": True,
            "chat_type": "private",
        })
        self.assertEqual(mock_post.call_args.kwargs["json"]["chat_id"], "12345")

    @patch("scripts.monitor_live.requests.post")
    def test_send_reports_destination_mismatch(self, mock_post):
        response = Mock()
        response.status_code = 200
        response.json.return_value = {
            "ok": True,
            "result": {"message_id": 988, "chat": {"id": -555, "type": "supergroup"}},
        }
        mock_post.return_value = response

        receipt = _telegram_send("token-not-logged", "12345", "hello")

        self.assertEqual(receipt["message_id"], 988)
        self.assertIs(receipt["chat_matches_config"], False)
        self.assertEqual(receipt["chat_type"], "supergroup")

    @patch("scripts.monitor_live.requests.post")
    def test_send_raises_on_telegram_rejection(self, mock_post):
        response = Mock()
        response.status_code = 400
        response.json.return_value = {
            "ok": False,
            "error_code": 400,
            "description": "chat not found",
        }
        mock_post.return_value = response

        with self.assertRaisesRegex(RuntimeError, "chat not found"):
            _telegram_send("token-not-logged", "12345", "hello")

    @patch("scripts.monitor_live.requests.post")
    def test_send_propagates_network_errors(self, mock_post):
        mock_post.side_effect = requests.Timeout("timeout")

        with self.assertRaises(requests.Timeout):
            _telegram_send("token-not-logged", "12345", "hello")
