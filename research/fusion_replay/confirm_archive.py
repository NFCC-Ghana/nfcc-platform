"""Build the 2025-2026 confirmation case files (three regions).

    python -m research.fusion_replay.confirm_archive chirps
    python -m research.fusion_replay.confirm_archive nwp
    python -m research.fusion_replay.confirm_archive gauges
    python -m research.fusion_replay.confirm_archive cases

Same construction as build_archive.py (2024 Accra), on data the 2024
study never touched. Accra keeps the 2024 box and grid. Kumasi and Tamale
use a 0.5 x 0.5 deg box around the district centre (src/exposure/
districts.py) and its four 0.25 deg weather-model points, which keeps the
download inside the Open-Meteo free daily quota. Only previous_day1 is
fetched.
"""

import gzip
import hashlib
import io
import json
import subprocess
import sys
import time
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import requests

from . import config as C
from .build_archive import _get
from .risk import forecast_risk, observed_risk

OUT = C.DATA / "confirm"
RAW = OUT / "raw"
GSOD_URL = "https://www.ncei.noaa.gov/data/global-summary-of-the-day/access/{year}/{station}.csv"


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def points(region):
    w, s, e, n = region["box"]
    half = C.GRID_STEP / 2
    return [
        (round(la, 4), round(lo, 4))
        for la in np.arange(s + half, n, C.GRID_STEP)
        for lo in np.arange(w + half, e, C.GRID_STEP)
    ]


def fetch_chirps():
    import ee

    ee.Initialize(project=C.GEE_PROJECT)
    RAW.mkdir(parents=True, exist_ok=True)
    col = ee.ImageCollection("UCSB-CHG/CHIRPS/DAILY").filterDate(C.CONFIRM_CHIRPS_START, C.CONFIRM_CHIRPS_END)
    for name, region in C.CONFIRM_REGIONS.items():
        geom = ee.Geometry.Rectangle(list(region["box"]))

        def box_mean(img, geom=geom):
            v = img.reduceRegion(ee.Reducer.mean(), geom, C.CHIRPS_SCALE_M).get("precipitation")
            return ee.Feature(None, {"date": img.date().format("YYYY-MM-dd"), "mm": v})

        rows = col.map(box_mean).getInfo()["features"]
        df = pd.DataFrame([r["properties"] for r in rows]).sort_values("date")
        df.to_csv(RAW / f"chirps_{name}.csv", index=False)
        pts = ee.FeatureCollection(
            [ee.Feature(ee.Geometry.Point([lo, la]), {"lat": la, "lon": lo}) for la, lo in points(region)]
        )
        sampled = col.first().reduceRegions(pts, ee.Reducer.first(), C.CHIRPS_SCALE_M).getInfo()["features"]
        land = [
            {"lat": f["properties"]["lat"], "lon": f["properties"]["lon"]}
            for f in sampled
            if f["properties"].get("first") is not None
        ]
        (RAW / f"land_{name}.json").write_text(json.dumps(land, indent=1))
        print(f"{name}: CHIRPS {len(df)} days ({df.date.iloc[0]}..{df.date.iloc[-1]}), land points {len(land)}")


def fetch_nwp():
    for name in C.CONFIRM_REGIONS:
        land = json.loads((RAW / f"land_{name}.json").read_text())
        for model in C.NWP_MODELS:
            out = RAW / f"nwp_{name}_{model}.json.gz"
            if out.exists():
                continue
            data = _get(
                {
                    "latitude": ",".join(str(p["lat"]) for p in land),
                    "longitude": ",".join(str(p["lon"]) for p in land),
                    "start_date": C.CONFIRM_FIRST_VALID,
                    "end_date": C.CONFIRM_LAST_VALID,
                    "hourly": "precipitation_previous_day1",
                    "models": model,
                    "timezone": "UTC",
                }
            )
            data = data if isinstance(data, list) else [data]
            payload = {
                "retrieved_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "region": name,
                "model": model,
                "points": land,
                "responses": data,
            }
            with gzip.open(out, "wt", encoding="utf-8") as f:
                json.dump(payload, f)
            print(f"{name} {model}: {len(data)} points")
            time.sleep(5)


def fetch_gauges():
    RAW.mkdir(parents=True, exist_ok=True)
    for region in C.CONFIRM_REGIONS.values():
        for sid in region["gauges"]:
            for year in (2025, 2026):
                out = RAW / f"gsod_{sid}_{year}.csv"
                if out.exists():
                    continue
                r = requests.get(GSOD_URL.format(year=year, station=sid), timeout=120)
                if r.status_code == 404:
                    print(f"{sid} {year}: not published")
                    continue
                r.raise_for_status()
                pd.read_csv(io.StringIO(r.text), dtype=str).to_csv(out, index=False)
                print(f"{sid} {year}: saved")


def nwp_daily(name, model):
    with gzip.open(RAW / f"nwp_{name}_{model}.json.gz", "rt", encoding="utf-8") as f:
        payload = json.load(f)
    per_point = []
    for resp in payload["responses"]:
        h = pd.DataFrame({"time": resp["hourly"]["time"], "v": resp["hourly"]["precipitation_previous_day1"]})
        h["date"] = h["time"].str[:10]
        g = h.groupby("date")["v"]
        per_point.append(g.sum(min_count=24).where(g.count() == 24))
    return pd.concat(per_point, axis=1).mean(axis=1, skipna=False), payload["retrieved_utc"]


def gauge_daily(sid):
    frames = [pd.read_csv(p, dtype=str) for p in sorted(RAW.glob(f"gsod_{sid}_*.csv"))]
    if not frames:
        return pd.Series(dtype=float)
    g = pd.concat(frames, ignore_index=True)
    flag = g["PRCP_ATTRIBUTES"].fillna("").str.strip()
    p = g["PRCP"].astype(float)
    ok = flag.isin(C.GAUGE_COMPLETE_FLAGS) & (p < 99.99)
    dates = pd.to_datetime(g.loc[ok, "DATE"]) - pd.Timedelta(days=C.GAUGE_LAG_DAYS)
    return pd.Series((p[ok] * 25.4).round(1).values, index=dates.dt.strftime("%Y-%m-%d"))


def build_cases():
    manifest = {"built_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "regions": {}}
    manifest["repository_commit"] = subprocess.run(
        ["git", "rev-parse", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    for name, region in C.CONFIRM_REGIONS.items():
        chirps = pd.read_csv(RAW / f"chirps_{name}.csv").set_index("date")["mm"]
        dates, rain = list(chirps.index), chirps.values.astype(float)
        idx = {d: i for i, d in enumerate(dates)}
        nwp, retrieved = {}, {}
        for m in C.NWP_MODELS:
            nwp[m], retrieved[m] = nwp_daily(name, m)
        gauges = {sid: gauge_daily(sid) for sid in region["gauges"]}
        rows = []
        last = min(C.CONFIRM_LAST_VALID, dates[-1])
        for v in pd.date_range(C.CONFIRM_FIRST_VALID, last).strftime("%Y-%m-%d"):
            i = idx[v]
            t = i - 1
            row = {
                "valid_date": v,
                "issue_date": dates[t],
                "persistence_risk": observed_risk(rain, t),
                "persistence_lag2_risk": observed_risk(rain, t - 2) if t - 2 >= 29 else np.nan,
                "target_mm": rain[i],
                "target_risk": observed_risk(rain, i),
            }
            for m, series in nwp.items():
                mm = series.get(v, np.nan)
                row[f"{m}_d1_mm"] = mm
                row[f"{m}_d1_risk"] = forecast_risk(rain, t, mm)
            for sid, series in gauges.items():
                row[f"gauge_{sid}_mm"] = series.get(v, np.nan)
            rows.append(row)
        cases = pd.DataFrame(rows)
        out = OUT / f"cases_{name}.csv"
        cases.to_csv(out, index=False, float_format="%.6g")
        manifest["regions"][name] = {
            "file": out.name,
            "sha256": _sha256(out),
            "rows": len(cases),
            "box": region["box"],
            "land_points": json.loads((RAW / f"land_{name}.json").read_text()),
            "gauges": region["gauges"],
            "nwp_retrieved_utc": retrieved,
            "missing_days": {c: int(cases[c].isna().sum()) for c in cases.columns if cases[c].isna().any()},
        }
        print(f"{name}: {len(cases)} cases, sha256 {manifest['regions'][name]['sha256'][:16]}")
    manifest["raw_sha256"] = {p.name: _sha256(p) for p in sorted(RAW.iterdir())}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=1))


if __name__ == "__main__":
    {"chirps": fetch_chirps, "nwp": fetch_nwp, "gauges": fetch_gauges, "cases": build_cases}[sys.argv[1]]()
