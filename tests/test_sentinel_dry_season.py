"""Sentinel-1 dry-season false floods (Nov-Dec 2026).

Against only the previous two months, the savanna north's dry-season drying
read as new water: Tamale "flooded" 49-56 km2 every December and January,
which produced 106 false "flood confirmed" outcomes and 92 EXTREME fused
tiers. New water must now also be new against the same season in earlier
years, and cover at least 1% of the analysis box.

Real-imagery checks (tests run offline): scripts/check_sentinel_live.py.
"""

import importlib

sp = importlib.import_module("src.hydrology.sentinel_processor")


def test_floor_scales_with_the_analysis_box():
    tamale_area, tamale_floor = sp._detection_floor(0.08, 9.4)
    default_area, default_floor = sp._detection_floor(0.05, 6.1)
    assert round(tamale_area) == 313 and round(tamale_floor, 2) == 3.13
    assert round(default_area) == 123 and round(default_floor, 2) == 1.23
    # A tiny box still needs 1 km2.
    assert sp._detection_floor(0.01, 6.0)[1] == sp._MIN_FLOOD_KM2


def test_the_same_season_in_earlier_years_is_part_of_the_baseline():
    assert sp._SEASONAL_BASELINE_YEARS >= 2
    assert sp._SEASONAL_WINDOW_PAD_DAYS >= 6
