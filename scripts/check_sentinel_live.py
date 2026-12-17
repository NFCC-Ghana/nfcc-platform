"""Check the Sentinel-1 flood detector against real imagery.

A known flood must be detected and known dry scenes must not be. Unit tests
mock Earth Engine, so they cannot catch a detector that is wrong about the
real world (the 5 cm analysis area, and the dry-season Tamale floods of
Nov-Dec 2026, both passed the unit tests). For the detection rate on many
real floods see research/flood_experiments/sar_baseline_eval.py. Needs Earth Engine credentials.

    python scripts/check_sentinel_live.py

Exits 1 if any case is wrong or Earth Engine is unavailable.
"""

from __future__ import annotations

import importlib
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

sp = importlib.import_module("src.hydrology.sentinel_processor")

# (label, lat, lon, radius_deg, date, flood expected)
CASES = [
    ("Mepe, Akosombo spill", 6.083, 0.483, 0.05, "2023-10-25", True),
    ("Mepe, no spill", 6.083, 0.483, 0.05, "2024-10-25", False),
    ("Mepe, no spill", 6.083, 0.483, 0.05, "2022-10-25", False),
    ("Tamale, dry December", 9.4, -0.84, 0.08, "2026-12-15", False),
    ("Tamale, dry December", 9.4, -0.84, 0.08, "2025-12-15", False),
    ("Tamale, dry January", 9.4, -0.84, 0.08, "2026-01-15", False),
    ("Mepe, Akosombo spill", 6.083, 0.483, 0.05, "2023-10-31", True),
    ("Tamale, dry December", 9.4, -0.84, 0.08, "2026-12-14", False),
    ("Tamale, dry February", 9.4, -0.84, 0.08, "2026-02-01", False),
    ("Ho, dry March", 6.6, 0.47, 0.05, "2026-03-15", False),
]


def main() -> int:
    logging.disable(logging.INFO)
    proc = sp.SentinelProcessor()
    if not proc.ee_initialized:
        print("Earth Engine unavailable")
        return 1
    wrong = 0
    for label, lat, lon, radius, date, expected in CASES:
        r = proc.detect_flood_at(label, lat, lon, radius, date)
        if r.get("source") != "Sentinel-1 SAR":
            print(f"FAIL {label} {date}: unavailable ({r.get('reason')})")
            wrong += 1
            continue
        ok = r["water_detected"] is expected
        wrong += not ok
        print(
            f"{'ok  ' if ok else 'FAIL'} {label} {date}: "
            f"{r['flood_extent_km2']} km2 new water, floor {r['min_flood_km2']}, "
            f"detected={r['water_detected']} (expected {expected})"
        )
    print(f"{len(CASES) - wrong} of {len(CASES)} correct")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())
