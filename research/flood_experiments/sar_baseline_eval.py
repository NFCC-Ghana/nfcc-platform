"""Choose the live Sentinel-1 detector's seasonal baseline on real floods.

Run: python -m research.flood_experiments.sar_baseline_eval OUT.csv
(Earth Engine credentials needed; about 30 minutes.)

Result on 17 Dec 2026 (47 floods, 39 controls; new water >= 1 km2):
recent baseline only 91% caught / 5% false alarms; + same-season median
83% / 3%; + 25th percentile 77% / 0% (adopted); + minimum 43% / 0%.
The minimum, briefly deployed, missed most real floods.

Scores four baseline rules on audited real floods and controls.

Positives: news flood onsets (2019+) where the research SAR audit
(UN-SPIDER method) measured >= 5 km2 of new water in the district.
Controls: same district, same week of year, another year, audit < 0.5 km2.
Area = new water inside the district polygon, same thresholds as the live
detector (VH/VV drops of 3/1.5 dB, after VH < -20 dB, JRC < 50%).
"""

import json
import logging
import sys
from datetime import timedelta

import ee
import pandas as pd

from src.hydrology.ee_auth import initialize_earth_engine

logging.disable(logging.INFO)
initialize_earth_engine()

a = pd.read_csv("research/flood_experiments/data/v2/raw/sar_audit.csv")
a["week"] = pd.to_datetime(a["week"])
pos = a[(a.kind == "onset") & (a.flood_km2 >= 5) & (a.week >= "2019-01-01")]
ctl = a[
    (a.kind == "control_same_place") & (a.flood_km2 < 0.5) & (a.week >= "2019-01-01")
].sample(40, random_state=1)
rows = pd.concat([pos.assign(label=1), ctl.assign(label=0)])
gaul = ee.FeatureCollection("FAO/GAUL/2015/level2")
land = ee.Image("JRC/GSW1_4/GlobalSurfaceWater").select("occurrence").unmask(0).lt(50)


def sm(i):
    return i.select(["VH", "VV"]).focalMedian(30, "circle", "meters")


def areas(code, week):
    geom = gaul.filter(ee.Filter.eq("ADM2_CODE", int(code))).geometry()
    ref = week + timedelta(days=10)  # window end: +-1 week around the onset week
    a0 = ref - timedelta(days=12)
    s1 = (
        ee.ImageCollection("COPERNICUS/S1_GRD")
        .filterBounds(geom)
        .filter(ee.Filter.eq("instrumentMode", "IW"))
        .filter(ee.Filter.listContains("transmitterReceiverPolarisation", "VH"))
        .filter(ee.Filter.eq("orbitProperties_pass", "ASCENDING"))
    )
    after_c = s1.filterDate(a0.strftime("%Y-%m-%d"), ref.strftime("%Y-%m-%d"))
    recent = s1.filterDate(
        (ref - timedelta(days=60)).strftime("%Y-%m-%d"),
        (ref - timedelta(days=30)).strftime("%Y-%m-%d"),
    )
    season = None
    for k in (1, 2, 3):
        c = s1.filterDate(
            (a0 - timedelta(days=365 * k + 12)).strftime("%Y-%m-%d"),
            (ref - timedelta(days=365 * k - 12)).strftime("%Y-%m-%d"),
        )
        season = c if season is None else season.merge(c)
    n = ee.List([after_c.size(), recent.size(), season.size()]).getInfo()
    if min(n) == 0:
        return None
    after = after_c.map(sm).median()

    def new_vs(base):
        return (
            base.select("VH")
            .subtract(after.select("VH"))
            .gt(3)
            .And(base.select("VV").subtract(after.select("VV")).gt(1.5))
        )

    base = after.select("VH").lt(-20).And(land).And(new_vs(recent.map(sm).median()))
    rules = {
        "recent_only": base,
        "season_median": base.And(new_vs(season.map(sm).median())),
        "season_p25": base.And(
            new_vs(
                season.map(sm).reduce(ee.Reducer.percentile([25])).rename(["VH", "VV"])
            )
        ),
        "season_min": base.And(new_vs(season.map(sm).min())),
    }
    img = ee.Image.cat([r.rename(k) for k, r in rules.items()]).multiply(
        ee.Image.pixelArea()
    )
    out = img.reduceRegion(
        ee.Reducer.sum(), geom, 30, maxPixels=1e11, tileScale=8
    ).getInfo()
    return {k: (out.get(k) or 0) / 1e6 for k in rules}


res = []
for i, r in enumerate(rows.itertuples()):
    try:
        x = areas(r.district_code, r.week)
    except Exception as e:
        x = None
        print("err", r.district_code, r.week.date(), str(e)[:80], flush=True)
    if x:
        x.update(
            code=r.district_code,
            week=str(r.week.date()),
            label=r.label,
            audit_km2=r.flood_km2,
        )
        res.append(x)
        print(i, json.dumps(x), flush=True)
out = pd.DataFrame(res)
out.to_csv(sys.argv[1], index=False)
for rule in ("recent_only", "season_median", "season_p25", "season_min"):
    caught = (out[out.label == 1][rule] >= 1).mean()
    false = (out[out.label == 0][rule] >= 1).mean()
    print(f"{rule:14s} floods caught {caught:.0%}  false alarms {false:.0%}")
