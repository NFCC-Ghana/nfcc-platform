"""Regression tests for /v1/alerts/... (src/api/v1/alerts.py) - the real,
now-only alert-review route surface. This module originally confirmed
the v1 layer was a thin pass-through with no duplicated logic against the
original /alerts routes; that dual surface was removed 2026-09-27 once
the dashboard and scripts/automated_risk_assessment.py were migrated to
/v1/alerts/* (see src/api/main.py's comment) - v1/alerts.py's own
docstring still documents that it calls the exact same underlying
alert_review.py/alerts.py/cap_export.py functions the removed routes
called, so there is exactly one place this logic lives either way.
"""


def test_v1_assess_then_visible_via_pending(api_client):
    resp = api_client.post(
        "/v1/alerts/assess", json={"location": "Kumasi", "precipitation": 90}
    )
    assert resp.status_code == 200
    assert resp.json()["queued"] is True
    alert_id = resp.json()["id"]

    pending = api_client.get("/v1/alerts/pending")
    assert any(a["id"] == alert_id for a in pending.json()["alerts"])


def test_v1_exercise_creates_real_exercise_alert(api_client):
    resp = api_client.post(
        "/v1/alerts/exercise", json={"location": "Ho", "risk_tier": "HIGH"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["cap_status"] == "Exercise"
    assert "DRILL" in data["message"]


def test_v1_pending_list_schema(api_client):
    api_client.post(
        "/v1/alerts/exercise", json={"location": "Sunyani", "risk_tier": "MODERATE"}
    )
    resp = api_client.get("/v1/alerts/pending")
    assert resp.status_code == 200
    data = resp.json()
    assert "count" in data and "alerts" in data
    assert isinstance(data["alerts"], list)
    if data["alerts"]:
        alert = data["alerts"][0]
        for key in ("id", "location", "score", "risk_tier", "status", "created_at"):
            assert key in alert


def test_v1_approve_exercise_never_sends_real_alert(api_client):
    """Approving through /v1/alerts must go through the exact same
    exercise-mode safety branch as the legacy route - it must never
    reach AlertEngine."""
    created = api_client.post(
        "/v1/alerts/exercise", json={"location": "Cape Coast", "risk_tier": "EXTREME"}
    )
    alert_id = created.json()["id"]

    resp = api_client.post(
        f"/v1/alerts/pending/{alert_id}/approve", json={"reviewed_by": "test"}
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "approved"
    assert data["send_result"]["alert_sent"] is False
    assert data["send_result"]["simulated"] is True


def test_v1_cap_xml_is_real_cap_document(api_client):
    created = api_client.post(
        "/v1/alerts/exercise", json={"location": "Tamale", "risk_tier": "HIGH"}
    )
    alert_id = created.json()["id"]

    resp = api_client.get(f"/v1/alerts/pending/{alert_id}/cap.xml")
    assert resp.status_code == 200
    assert "<?xml" in resp.text
    assert "<alert" in resp.text
    assert "Tamale" in resp.text


def test_v1_assess_basis_defaults_to_forecast(api_client):
    """basis distinguishes which real rainfall signal an assessment used
    (src/models/rare_event_verification.py found antecedent accumulation
    has meaningfully better rare-event skill than forecast/same-day
    scoring, so the automated pipeline now runs both independently) -
    existing callers that don't set it must keep working exactly as
    before, defaulting to the original forecast-based behavior."""
    resp = api_client.post(
        "/v1/alerts/assess", json={"location": "Kumasi", "precipitation": 90}
    )
    assert resp.status_code == 200
    assert resp.json()["basis"] == "forecast_next_24h"


def test_v1_assess_basis_passes_through_when_set(api_client):
    resp = api_client.post(
        "/v1/alerts/assess",
        json={
            "location": "Kumasi",
            "precipitation": 90,
            "basis": "antecedent_3d_accumulation",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["basis"] == "antecedent_3d_accumulation"

    pending = api_client.get("/v1/alerts/pending")
    row = next(a for a in pending.json()["alerts"] if a["id"] == data["id"])
    assert row["basis"] == "antecedent_3d_accumulation"


def test_v1_assess_score_override_bypasses_precipitation_curve(api_client):
    """A fluvial/dam-river reading is already a 0-100 risk score, not a
    rainfall depth - feeding it through calculate_score(precipitation)
    would silently distort it (e.g. a WARNING=45 risk would inflate to
    ~92 via the rainfall-mm curve, meant for depths not risk points).
    score_override must be used verbatim instead."""
    resp = api_client.post(
        "/v1/alerts/assess",
        json={
            "location": "Kumasi",
            "precipitation": 45.0,
            "score_override": 45.0,
            "basis": "dam_river_pathway",
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["score"] == 45.0
    assert data["basis"] == "dam_river_pathway"


def test_v1_assess_uses_district_drainage_like_the_dashboard(api_client):
    """The queued alert must carry the score the operator saw. Accra
    Central's drainage factor makes 25 mm a 72 CRITICAL on /situation;
    /assess used to drop it and queue 60 HIGH."""
    from src.alerts.formatter import calculate_score

    resp = api_client.post(
        "/v1/alerts/assess",
        json={"location": "Accra Central", "precipitation": 25.0, "exercise": True},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["score"] == calculate_score(25.0, district="Accra Central")
    assert data["score"] > calculate_score(25.0)
    assert data["risk_tier"] == "CRITICAL"


def test_v1_history_and_stats_schema(api_client):
    resp = api_client.get("/v1/alerts/history")
    assert resp.status_code == 200
    assert "data" in resp.json()

    resp = api_client.get("/v1/alerts/stats")
    assert resp.status_code == 200
    assert "by_risk_tier" in resp.json()
