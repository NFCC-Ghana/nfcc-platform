"""The review queue only holds alerts about current weather.

Before this, 165 real alerts (19 Sep - 7 Dec 2026) sat in the queue
unreviewed. Every one described rain that had already passed, and any of
them could still have been approved and sent as an evacuation message.
"""

from datetime import datetime, timedelta
from unittest.mock import patch

from fastapi.testclient import TestClient

from src.alerts.engine import AlertEngine
from src.api.main import app
from src.database.alert_db import get_db, get_pending_alert
from tests.test_alert_approval_key import (
    _api_headers,
    _queue_exercise_alert,
    _queue_real_alert,
)


def _age(alert_id: int, hours: float) -> None:
    created = (datetime.now() - timedelta(hours=hours)).isoformat()
    with get_db() as conn:
        conn.execute(
            "UPDATE pending_alerts SET created_at = ? WHERE id = ?",
            (created, alert_id),
        )
        conn.commit()


def _approve(client: TestClient, alert_id: int):
    return client.post(
        f"/v1/alerts/pending/{alert_id}/approve",
        json={"reviewed_by": "tester"},
        headers=_api_headers(),
    )


def test_old_alert_cannot_be_approved():
    with patch.object(AlertEngine, "process") as process, TestClient(app) as client:
        alert_id = _queue_real_alert(client, location="Ho")
        _age(alert_id, 30)
        resp = _approve(client, alert_id)
    assert resp.status_code == 409
    assert "expired" in resp.json()["detail"]
    process.assert_not_called()
    row = get_pending_alert(alert_id)
    assert row["status"] == "expired"
    assert row["reviewed_by"].startswith("system:")


def test_listing_the_queue_expires_old_alerts():
    with TestClient(app) as client:
        old = _queue_real_alert(client, location="Sunyani")
        _age(old, 25)
        fresh = _queue_exercise_alert(client, location="Kumasi")
        resp = client.get("/v1/alerts/pending", headers=_api_headers())
    assert resp.status_code == 200
    ids = {a["id"] for a in resp.json()["alerts"]}
    assert old not in ids
    assert fresh in ids
    assert get_pending_alert(old)["status"] == "expired"


def test_newer_assessment_replaces_older_one():
    with TestClient(app) as client:
        first = _queue_real_alert(client, location="Cape Coast")
        second = _queue_real_alert(client, location="Cape Coast")
    assert get_pending_alert(first)["status"] == "superseded"
    assert get_pending_alert(second)["status"] == "pending"


def test_eased_conditions_retire_the_waiting_alert():
    with TestClient(app) as client:
        alert_id = _queue_real_alert(client, location="Tema")
        resp = client.post(
            "/v1/alerts/assess",
            json={"location": "Tema", "precipitation": 0, "score_override": 5},
            headers=_api_headers(),
        )
    assert resp.json()["queued"] is False
    assert resp.json()["superseded"] == 1
    assert get_pending_alert(alert_id)["status"] == "superseded"


def test_other_districts_and_signals_are_untouched():
    with TestClient(app) as client:
        tamale = _queue_real_alert(client, location="Tamale")
        drill = _queue_exercise_alert(client, location="Accra Central")
        client.post(
            "/v1/alerts/assess",
            json={
                "location": "Tamale",
                "precipitation": 0,
                "score_override": 60,
                "basis": "antecedent_3d_accumulation",
            },
            headers=_api_headers(),
        )
        _queue_real_alert(client, location="Accra Central")
    assert get_pending_alert(tamale)["status"] == "pending"
    assert get_pending_alert(drill)["status"] == "pending"
