"""Fixed settings for the 2024 Greater Accra forecast-fusion replay.

Everything that could be tuned is set here, before any test-block outcome
is looked at. ANALYSIS_PLAN.md explains each choice; changing one after
the test block has been scored would invalidate the study.
"""

from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA = ROOT / "data"
RESULTS = ROOT / "results"
GEE_PROJECT = "nfcc-earth-engine-2026"

# Greater Accra box (west, south, east, north), the same box as the
# platform's original CHIRPS archive (data/processed/chirps_accra_2024.csv).
BOX = (-0.7, 5.3, 0.3, 6.0)
CHIRPS_SCALE_M = 5566  # CHIRPS native 0.05 deg

# Weather-model grid: 0.25 deg cell centres inside the box, the native
# resolution of the coarsest common models. Points over the sea (no
# CHIRPS data) are dropped, so the forecast is a land mean like CHIRPS.
GRID_STEP = 0.25

# Archive period. CHIRPS starts 30 days early so the z-score window is
# full on 1 January; the last valid date is 31 December 2024.
CHIRPS_START = "2023-12-01"
FIRST_VALID = "2024-01-02"
LAST_VALID = "2024-12-31"

# Open-Meteo Previous Model Runs API: global models with a complete 2024
# record from late January (checked 18 Dec 2026). UKMO is excluded: its
# archive starts on 9 Aug 2024, after the weight block.
NWP_MODELS = [
    "ecmwf_ifs025",
    "gfs_global",
    "icon_global",
    "jma_gsm",
    "meteofrance_arpege_world",
    "gem_global",
    "cma_grapes_global",
    "bom_access_global",
]
# day1: each hour comes from a run started about 24 h earlier (primary).
# day2: about 48 h earlier; every run is certainly published by the
# decision time, so it is the strict-availability sensitivity.
NWP_VARIABLES = ["precipitation_previous_day1", "precipitation_previous_day2"]

# Gauges inside the box (GMet synoptic stations via NOAA GSOD).
GAUGES = {"65472099999": "Kotoka International", "65473099999": "Tema"}
GAUGE_COMPLETE_FLAGS = {"D", "F", "G"}  # complete 24 h totals only
GAUGE_LAG_DAYS = 1  # report dated D measures the satellite day D-1
# (research/flood_experiments/results/station_check: lag +1 fits best)

# Blocks by valid date (never shuffled).
WEIGHT_BLOCK = ("2024-01-02", "2024-06-30")
CALIBRATION_BLOCK = ("2024-07-01", "2024-08-31")
TEST_BLOCK = ("2024-09-01", "2024-12-31")

# Evaluation constants.
EVENT_RISK = 25.0  # flood-relevant day (Moderate tier of the index)
EVENT_RISK_SENSITIVITY = (15.0, 40.0)
GAUGE_EVENT_MM = 20.0  # heavy-rain day at a gauge
ALPHA = 0.10  # 90% intervals
COVERAGE_TOLERANCE = 0.05  # H3: within 5 percentage points
BOOTSTRAP_BLOCK_DAYS = 7
BOOTSTRAP_RESAMPLES = 2000
DM_LAG_DAYS = 7
REPLICATES = 200
SEED = 20241218
EPS = 1e-6

# --- Confirmation study (2025-2026, CONFIRMATION_PLAN.md) -------------------
# Data never used by the 2024 study. Kumasi and Tamale: 0.5 x 0.5 deg box
# around the district centre in src/exposure/districts.py, each containing
# its GMet synoptic gauge.
CONFIRM_CHIRPS_START = "2024-12-01"
CONFIRM_CHIRPS_END = "2026-12-01"  # exclusive; CHIRPS in Earth Engine ends 30 Nov 2026
CONFIRM_FIRST_VALID = "2025-01-01"
CONFIRM_LAST_VALID = "2026-11-30"
CONFIRM_REGIONS = {
    "accra": {"box": BOX, "gauges": ["65472099999", "65473099999"]},
    "kumasi": {"box": (-1.87, 6.42, -1.37, 6.92), "gauges": ["65442099999"]},
    "tamale": {"box": (-1.09, 9.15, -0.59, 9.65), "gauges": ["65418099999"]},
}
