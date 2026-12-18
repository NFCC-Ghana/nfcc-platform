"""Build the 2024 one-day-ahead case file for the fusion replay.

    python -m research.fusion_replay.build_archive chirps   # Earth Engine
    python -m research.fusion_replay.build_archive nwp      # Open-Meteo Previous Model Runs
    python -m research.fusion_replay.build_archive cases    # assemble + checksum

One row per valid date v (issue date t = v - 1, decision at 00:00 UTC on
v). Every input column holds only what existed by the decision time under
the stated availability rules; the target columns are for scoring only.
Raw downloads are cached under data/raw/ and hashed in the manifest, so
the case file can be rebuilt byte for byte.
"""

import gzip
import hashlib
import json
import subprocess
import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests

from . import config as C
from .risk import forecast_risk, observed_risk

RAW = C.DATA / "raw"
PREVIOUS_RUNS = "https://previous-runs-api.open-meteo.com/v1/forecast"
GSOD = C.ROOT.parent / "flood_experiments" / "data" / "stations" / "gsod"


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def grid_points():
    w, s, e, n = C.BOX
    half = C.GRID_STEP / 2
    lons = np.arange(w + half, e, C.GRID_STEP)
    lats = np.arange(s + half, n, C.GRID_STEP)
    return [(round(la, 4), round(lo, 4)) for la in lats for lo in lons]


# --- CHIRPS (Earth Engine) -------------------------------------------------


def fetch_chirps():
    import ee

    ee.Initialize(project=C.GEE_PROJECT)
    region = ee.Geometry.Rectangle(list(C.BOX))
    col = ee.ImageCollection("UCSB-CHG/CHIRPS/DAILY").filterDate(
        C.CHIRPS_START, "2025-01-01"
    )

    def box_mean(img):
        v = img.reduceRegion(ee.Reducer.mean(), region, C.CHIRPS_SCALE_M).get("precipitation")
        return ee.Feature(None, {"date": img.date().format("YYYY-MM-dd"), "mm": v})

    rows = col.map(box_mean).getInfo()["features"]
    df = pd.DataFrame([r["properties"] for r in rows]).sort_values("date")
    RAW.mkdir(parents=True, exist_ok=True)
    df.to_csv(RAW / "chirps_box_mean.csv", index=False)

    # Land mask for the weather-model grid: a point counts if CHIRPS has
    # data there (CHIRPS is land-only).
    img = col.first()
    pts = ee.FeatureCollection(
        [ee.Feature(ee.Geometry.Point([lo, la]), {"lat": la, "lon": lo}) for la, lo in grid_points()]
    )
    sampled = img.reduceRegions(pts, ee.Reducer.first(), C.CHIRPS_SCALE_M).getInfo()["features"]
    land = [
        {"lat": f["properties"]["lat"], "lon": f["properties"]["lon"]}
        for f in sampled
        if f["properties"].get("first") is not None
    ]
    (RAW / "land_points.json").write_text(json.dumps(land, indent=1))
    print(f"CHIRPS days: {len(df)} ({df.date.iloc[0]} to {df.date.iloc[-1]}); land points {len(land)}/{len(grid_points())}")


# --- Weather models (Open-Meteo Previous Model Runs API) --------------------


def _get(params, attempts=6):
    for a in range(attempts):
        try:
            r = requests.get(PREVIOUS_RUNS, params=params, timeout=180)
            if r.status_code == 429:
                time.sleep(60 * (a + 1))
                continue
            r.raise_for_status()
            return r.json()
        except requests.RequestException as e:
            print(f"  retry {a + 1}: {e}")
            time.sleep(10 * (a + 1))
    raise RuntimeError(f"Open-Meteo failed: {params['models']}")


def fetch_nwp():
    land = json.loads((RAW / "land_points.json").read_text())
    lats = ",".join(str(p["lat"]) for p in land)
    lons = ",".join(str(p["lon"]) for p in land)
    for model in C.NWP_MODELS:
        out = RAW / f"nwp_{model}.json.gz"
        if out.exists():
            print(f"{model}: cached")
            continue
        data = _get(
            {
                "latitude": lats,
                "longitude": lons,
                "start_date": "2024-01-01",
                "end_date": C.LAST_VALID,
                "hourly": ",".join(C.NWP_VARIABLES),
                "models": model,
                "timezone": "UTC",
            }
        )
        if isinstance(data, dict):
            data = [data]
        payload = {
            "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "model": model,
            "points": land,
            "responses": data,
        }
        with gzip.open(out, "wt", encoding="utf-8") as f:
            json.dump(payload, f)
        print(f"{model}: {len(data)} points saved")
        time.sleep(5)


def nwp_daily(model, variable):
    """Daily land-mean total for each date; NaN unless every hour at every
    land point is present."""
    with gzip.open(RAW / f"nwp_{model}.json.gz", "rt", encoding="utf-8") as f:
        payload = json.load(f)
    per_point = []
    for resp in payload["responses"]:
        h = pd.DataFrame({"time": resp["hourly"]["time"], "v": resp["hourly"][variable]})
        h["date"] = h["time"].str[:10]
        g = h.groupby("date")["v"]
        daily = g.sum(min_count=24).where(g.count() == 24)
        per_point.append(daily)
    df = pd.concat(per_point, axis=1)
    return df.mean(axis=1, skipna=False), payload["retrieved_utc"]


# --- Gauges (GMet via NOAA GSOD) --------------------------------------------


def gauge_daily(station):
    g = pd.read_csv(GSOD / f"{station}_2024.csv", dtype=str)
    flag = g["PRCP_ATTRIBUTES"].fillna("").str.strip()
    p = g["PRCP"].astype(float)
    ok = flag.isin(C.GAUGE_COMPLETE_FLAGS) & (p < 99.99)
    # A report dated D measures the satellite day D - lag.
    dates = pd.to_datetime(g.loc[ok, "DATE"]) - pd.Timedelta(days=C.GAUGE_LAG_DAYS)
    return pd.Series((p[ok] * 25.4).round(1).values, index=dates.dt.strftime("%Y-%m-%d"))


# --- Assemble ----------------------------------------------------------------


def build_cases():
    chirps = pd.read_csv(RAW / "chirps_box_mean.csv").set_index("date")["mm"]
    dates = list(chirps.index)
    rain = chirps.values.astype(float)
    idx = {d: i for i, d in enumerate(dates)}

    nwp = {}
    retrieved = {}
    for m in C.NWP_MODELS:
        for var in C.NWP_VARIABLES:
            nwp[(m, var)], retrieved[m] = nwp_daily(m, var)
    gauges = {sid: gauge_daily(sid) for sid in C.GAUGES}

    rows = []
    for v in pd.date_range(C.FIRST_VALID, C.LAST_VALID).strftime("%Y-%m-%d"):
        i = idx[v]
        t = i - 1
        row = {
            "valid_date": v,
            "issue_date": dates[t],
            "chirps_mm_issue": rain[t],
            "persistence_risk": observed_risk(rain, t),
            "target_mm": rain[i],
            "target_risk": observed_risk(rain, i),
        }
        for (m, var), series in nwp.items():
            tag = "d1" if var.endswith("day1") else "d2"
            mm = series.get(v, np.nan)
            row[f"{m}_{tag}_mm"] = mm
            row[f"{m}_{tag}_risk"] = forecast_risk(rain, t, mm)
        for sid, series in gauges.items():
            row[f"gauge_{sid}_mm"] = series.get(v, np.nan)
        rows.append(row)

    cases = pd.DataFrame(rows)
    out = C.DATA / "cases_2024.csv"
    cases.to_csv(out, index=False, float_format="%.6g")

    commit = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    manifest = {
        "file": out.name,
        "sha256": _sha256(out),
        "rows": len(cases),
        "built_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "repository_commit": commit,
        "box": C.BOX,
        "land_points": json.loads((RAW / "land_points.json").read_text()),
        "nwp_models": C.NWP_MODELS,
        "nwp_retrieved_utc": retrieved,
        "gauges": C.GAUGES,
        "raw_sha256": {p.name: _sha256(p) for p in sorted(RAW.iterdir())},
        "missing_days": {c: int(cases[c].isna().sum()) for c in cases.columns if cases[c].isna().any()},
    }
    (C.DATA / "cases_2024.manifest.json").write_text(json.dumps(manifest, indent=1))
    print(f"{len(cases)} cases -> {out.name}  sha256 {manifest['sha256'][:16]}")
    for k, n in manifest["missing_days"].items():
        print(f"  {k}: {n} missing")


if __name__ == "__main__":
    {"chirps": fetch_chirps, "nwp": fetch_nwp, "cases": build_cases}[sys.argv[1]]()
