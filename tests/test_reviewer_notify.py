"""The reviewer hears about each new real alert once, not every 3 hours.

Nobody was told the queue had work, so 165 alerts expired unseen.
"""

from unittest.mock import patch

from fastapi.testclient import TestClient

from src.alerts.reviewer_notify import notify_reviewer, should_notify
from src.api.main import app
from tests.test_alert_approval_key import _api_headers, _queue_exercise_alert

SEND = "src.alerts.reviewer_notify.send_telegram_message"
CHAT = "src.alerts.reviewer_notify.settings.REVIEWER_TELEGRAM_CHAT_ID"


def _assess(client, location, score, basis="forecast_next_24h"):
    resp = client.post(
        "/v1/alerts/assess",
        json={
            "location": location,
            "precipitation": 0,
            "score_override": score,
            "basis": basis,
        },
        headers=_api_headers(),
    )
    assert resp.status_code == 200
    return resp.json()


def test_should_notify_rules():
    assert should_notify("MODERATE", [])
    assert should_notify("HIGH", ["MODERATE"])
    assert not should_notify("HIGH", ["HIGH"])
    assert not should_notify("MODERATE", ["CRITICAL"])


def test_new_alert_notifies_once_then_only_when_worse():
    with patch(CHAT, "12345"), patch(
        SEND, return_value={"success": True}
    ) as send, TestClient(app) as client:
        _assess(client, "Ho", 40)  # new: MODERATE
        _assess(client, "Ho", 40)  # same tier again: quiet
        _assess(client, "Ho", 60)  # worse: HIGH
        _assess(client, "Ho", 45)  # eased: quiet
    assert send.call_count == 2
    chat_id, text = send.call_args_list[1].args
    assert chat_id == "12345"
    assert "HIGH flood alert waiting for review" in text
    assert "Ho" in text


def test_no_notification_for_drills_or_low_scores():
    with patch(CHAT, "12345"), patch(
        SEND, return_value={"success": True}
    ) as send, TestClient(app) as client:
        _queue_exercise_alert(client, location="Kumasi")
        _assess(client, "Kumasi", 5)
    send.assert_not_called()


def test_failed_notification_still_queues_the_alert():
    with patch(CHAT, "12345"), patch(
        SEND, side_effect=RuntimeError("network down")
    ), TestClient(app) as client:
        body = _assess(client, "Sunyani", 60)
    assert body["queued"] is True


def test_no_reviewer_configured_sends_nothing():
    with patch(CHAT, None), patch(SEND) as send:
        assert notify_reviewer(1, "Tamale", "HIGH", 60, "forecast_next_24h") is None
    send.assert_not_called()
