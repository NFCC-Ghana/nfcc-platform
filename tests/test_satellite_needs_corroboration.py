"""A lone Sentinel-1 detection must not make a district EXTREME.

Nov-Dec 2026: a false detection at Tamale (dry-season drying read as new
water) made 92 decision cards EXTREME with no rain, river or reports.
Like rainfall, one heuristic radar pass alone now stops at CRITICAL; any
second pathway of 30+ lifts it to EXTREME."""

from src.alerts.formatter import get_risk_tier
from src.api.routes.decision_card import build_confidence

DRY_SITUATION = {
    "score": 0.0,
    "satellite": {"source": "Sentinel-1 SAR", "water_detected": True},
}


def test_satellite_alone_is_critical_not_extreme():
    result = build_confidence(
        "Tamale", dict(DRY_SITUATION), sat_confirmed=True, verified=0
    )
    assert get_risk_tier(result.unified_risk) == "CRITICAL"
    assert 70 <= result.unified_risk < 85


def test_satellite_plus_rain_is_extreme():
    wet = dict(DRY_SITUATION, score=35.0)
    result = build_confidence("Tamale", wet, sat_confirmed=True, verified=0)
    assert get_risk_tier(result.unified_risk) == "EXTREME"
