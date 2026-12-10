from unittest.mock import Mock, patch

import pytest
import requests

from scripts.monitor_live import _telegram_send


@patch("scripts.monitor_live.requests.post")
def test_telegram_send_returns_receipt_and_confirms_destination(mock_post):
    response = Mock()
    response.status_code = 200
    response.json.return_value = {
        "ok": True,
        "result": {
            "message_id": 987,
            "chat": {"id": 12345, "type": "private"},
        },
    }
    mock_post.return_value = response

    receipt = _telegram_send("token-not-logged", "12345", "hello")

    assert receipt == {
        "message_id": 987,
        "chat_matches_config": True,
        "chat_type": "private",
    }
    assert mock_post.call_args.kwargs["json"]["chat_id"] == "12345"


@patch("scripts.monitor_live.requests.post")
def test_telegram_send_reports_destination_mismatch_without_retry_signal(mock_post):
    response = Mock()
    response.status_code = 200
    response.json.return_value = {
        "ok": True,
        "result": {
            "message_id": 988,
            "chat": {"id": -555, "type": "supergroup"},
        },
    }
    mock_post.return_value = response

    receipt = _telegram_send("token-not-logged", "12345", "hello")

    assert receipt["message_id"] == 988
    assert receipt["chat_matches_config"] is False
    assert receipt["chat_type"] == "supergroup"


@patch("scripts.monitor_live.requests.post")
def test_telegram_send_raises_on_telegram_rejection(mock_post):
    response = Mock()
    response.status_code = 400
    response.json.return_value = {
        "ok": False,
        "error_code": 400,
        "description": "chat not found",
    }
    mock_post.return_value = response

    with pytest.raises(RuntimeError, match="chat not found"):
        _telegram_send("token-not-logged", "12345", "hello")


@patch("scripts.monitor_live.requests.post")
def test_telegram_send_propagates_network_errors(mock_post):
    mock_post.side_effect = requests.Timeout("timeout")

    with pytest.raises(requests.Timeout):
        _telegram_send("token-not-logged", "12345", "hello")
