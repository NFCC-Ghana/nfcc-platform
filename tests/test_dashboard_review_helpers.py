"""Dashboard helpers behind the review queue, outcome summary and lead
time tile."""

from datetime import datetime, timedelta, timezone

import pytest

dashboard = pytest.importorskip("hackathon.app.pages.dashboard")

NOW = datetime(2026, 12, 18, 14, 0, tzinfo=timezone.utc)


def _sent(hours_ago):
    return {"id": hours_ago, "reviewed_at": (NOW - timedelta(hours=hours_ago)).replace(tzinfo=None).isoformat()}


def test_only_recent_alerts_can_be_retracted():
    recent, older = dashboard.split_by_retract_window(
        [_sent(1), _sent(71), _sent(73), _sent(24 * 90)], now=NOW
    )
    assert [a["id"] for a in recent] == [1, 71]
    assert [a["id"] for a in older] == [73, 24 * 90]


def test_alert_of_unknown_age_is_never_retractable():
    recent, older = dashboard.split_by_retract_window(
        [{"id": 1, "reviewed_at": None}, {"id": 2, "reviewed_at": "garbage"}], now=NOW
    )
    assert recent == [] and len(older) == 2


def test_outcome_summary_counts_checked_not_just_confirmed():
    preds = [{"outcome": "no_evidence_found"}] * 3 + [
        {"outcome": "flood_confirmed"},
        {"outcome": None},
    ]
    assert dashboard.summarise_outcomes(preds) == {
        "checked": 4,
        "confirmed": 1,
        "pending": 1,
    }


@pytest.mark.parametrize("tier", ["LOW", "VERY_LOW"])
def test_no_lead_time_number_at_low_risk(tier):
    assert dashboard._lead_time_display(tier, 72) == ("—", "no flood expected")


def test_lead_time_shown_when_risk_is_raised():
    assert dashboard._lead_time_display("CRITICAL", 3) == ("3", "hours")


def test_sources_phrase_singular_and_plural():
    assert dashboard._sources_phrase(1) == "1 evidence source reporting"
    assert dashboard._sources_phrase(3) == "3 evidence sources reporting"
