"""Score the 2025-2026 confirmation study exactly as CONFIRMATION_PLAN.md says.

    python -m research.fusion_replay.confirm_analysis

Writes results/confirm/results.json and results/confirm/scored_<region>.csv.
Nothing here is fitted on 2025-2026 outcomes.
"""

import json

import numpy as np
import pandas as pd

from . import config as C
from .analysis import block_bootstrap_index, errors, holm, paired_test

Q_CONST = 16.1524  # 2024 calibration block, F2 (results/primary/results.json)
GAMMA = 6.0341  # 2024 calibration block, median non-zero spread
Q_SIGMA = 1.0009  # 2024 calibration block, 57th of 62 scaled residuals
BOM_END = "2025-07-05"
SEASONS = {
    "major_AprJul": ["04", "05", "06", "07"],
    "minor_SepNov": ["09", "10", "11"],
    "dry_DecMar_Aug": ["12", "01", "02", "03", "08"],
}


def load(region):
    c = pd.read_csv(C.DATA / "confirm" / f"cases_{region}.csv")
    X = pd.DataFrame({"P": c["persistence_risk"]})
    for m in C.NWP_MODELS:
        X[m] = c[f"{m}_d1_risk"]
    return c, X


def forecasts(c, X):
    nwp = X.drop(columns="P")
    return {
        "F2_median": X.median(axis=1).clip(0, 100),
        "F0_static": X.mean(axis=1).clip(0, 100),
        "F5_nwp_mean": nwp.mean(axis=1).clip(0, 100),
        "P": X["P"],
        "P2_realistic": c["persistence_lag2_risk"],
        **{m: X[m] for m in C.NWP_MODELS},
    }


def interval_stats(lo, hi, y, event):
    inside = ((y >= lo) & (y <= hi)).astype(float)
    a = C.ALPHA
    iscore = (hi - lo) + (2 / a) * (lo - y).clip(lower=0) + (2 / a) * (y - hi).clip(lower=0)
    rng = np.random.default_rng(C.SEED)
    v = inside.values
    boots = [v[block_bootstrap_index(len(v), rng)].mean() for _ in range(C.BOOTSTRAP_RESAMPLES)]
    return {
        "coverage": float(inside.mean()),
        "coverage_ci95": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
        "within_85_95": bool(abs(inside.mean() - 0.9) <= C.COVERAGE_TOLERANCE),
        "coverage_event_days": float(inside[event].mean()) if event.any() else None,
        "coverage_other_days": float(inside[~event].mean()),
        "event_days": int(event.sum()),
        "mean_width": float((hi - lo).mean()),
        "interval_score": float(iscore.mean()),
    }


def contingency(warn, event):
    hits = int((warn & event).sum())
    misses = int((~warn & event).sum())
    fa = int((warn & ~event).sum())
    return {
        "hits": hits,
        "misses": misses,
        "false_alarms": fa,
        "pod": hits / (hits + misses) if hits + misses else None,
        "far": fa / (hits + fa) if hits + fa else None,
        "csi": hits / (hits + misses + fa) if hits + misses + fa else None,
    }


def csi_diff_ci(pa, pb, y, cut):
    rng = np.random.default_rng(C.SEED)
    ok = pa.notna() & pb.notna()
    wa, wb, ev = (pa[ok] >= cut).values, (pb[ok] >= cut).values, (y[ok] >= cut).values

    def csi(w, e):
        d = (w & e).sum() + (~w & e).sum() + (w & ~e).sum()
        return (w & e).sum() / d if d else np.nan

    boots = []
    for _ in range(C.BOOTSTRAP_RESAMPLES):
        i = block_bootstrap_index(len(ev), rng)
        boots.append(csi(wa[i], ev[i]) - csi(wb[i], ev[i]))
    return {"diff": float(csi(wa, ev) - csi(wb, ev)),
            "ci95": [float(np.nanpercentile(boots, 2.5)), float(np.nanpercentile(boots, 97.5))]}


def gauge_mm(c, region):
    cols = [f"gauge_{s}_mm" for s in C.CONFIRM_REGIONS[region]["gauges"]]
    g = c[cols]
    ok = g.notna().any(axis=1)
    obs = g[ok].mean(axis=1)
    nwp_mm = c[[f"{m}_d1_mm" for m in C.NWP_MODELS]]
    rain = {"fused_median_mm": nwp_mm.median(axis=1), "persistence_mm": c["target_mm"].shift(1)}
    rain.update({m: c[f"{m}_d1_mm"] for m in C.NWP_MODELS})
    from scipy import stats

    out = {"days": int(ok.sum()), "wet_days": int((obs >= 1).sum()), "heavy_days": int((obs >= 20).sum())}
    for k, r in rain.items():
        r = r[ok]
        v = r.notna()
        out[k] = {
            "spearman": float(stats.spearmanr(r[v], obs[v]).statistic) if v.sum() > 2 else None,
            "wet_1mm": contingency(r[v] >= 1, obs[v] >= 1),
            "heavy_20mm": contingency(r[v] >= 20, obs[v] >= 20),
        }
    return out


def run():
    res = {"settings": {"q_const": Q_CONST, "gamma": GAMMA, "q_sigma": Q_SIGMA}, "regions": {}}
    c1, c2 = {}, {}
    for region in C.CONFIRM_REGIONS:
        c, X = load(region)
        y = c.target_risk
        f = forecasts(c, X)
        r = {"n": len(c), "scores": {k: errors(v, y) for k, v in f.items()}}
        r["C1_F2_vs_P"] = paired_test(f["F2_median"] - y, f["P"] - y)
        r["C2_F2_vs_ICON"] = paired_test(f["F2_median"] - y, f["icon_global"] - y)
        r["F2_vs_P2_realistic"] = paired_test(f["F2_median"] - y, f["P2_realistic"] - y)
        r["F2_vs_each_model"] = {m: paired_test(f["F2_median"] - y, f[m] - y) for m in C.NWP_MODELS}
        c1[region] = r["C1_F2_vs_P"]["p_one_sided_a_better"]
        c2[region] = r["C2_F2_vs_ICON"]["p_one_sided_a_better"]

        event = y >= C.EVENT_RISK
        r["event_day_mae"] = {k: errors(v[event], y[event]) for k, v in f.items()}
        r["warnings"] = {}
        for cut in (25.0, 50.0):
            ev = y >= cut
            r["warnings"][str(cut)] = {
                k: contingency(f[k][f[k].notna()] >= cut, ev[f[k].notna()])
                for k in ("F2_median", "F0_static", "P", "P2_realistic", "icon_global")
            }
            r["warnings"][str(cut)]["csi_F2_minus_P"] = csi_diff_ci(f["F2_median"], f["P"], y, cut)
            r["warnings"][str(cut)]["csi_F2_minus_ICON"] = csi_diff_ci(f["F2_median"], f["icon_global"], y, cut)

        month = c.valid_date.str[5:7]
        r["seasons"] = {
            s: {k: errors(v[month.isin(ms)], y[month.isin(ms)])["mae"] for k, v in f.items()}
            for s, ms in SEASONS.items()
        }
        if region == "tamale":
            wet = month.isin(["05", "06", "07", "08", "09", "10"])
            r["seasons"]["tamale_wet_MayOct"] = {k: errors(v[wet], y[wet])["mae"] for k, v in f.items()}

        if region == "accra":
            f2 = f["F2_median"]
            r["C3_interval_const"] = interval_stats((f2 - Q_CONST).clip(0, 100), (f2 + Q_CONST).clip(0, 100), y, event)
            sig = X.std(axis=1, ddof=0)
            half = Q_SIGMA * (sig + GAMMA)
            r["interval_disagreement"] = interval_stats((f2 - half).clip(0, 100), (f2 + half).clip(0, 100), y, event)

        before = c.valid_date <= BOM_END
        nobom = X.drop(columns="bom_access_global")
        r["dropout"] = {
            "F2_before_bom_end": errors(f["F2_median"][before], y[before])["mae"],
            "F2_after_bom_end": errors(f["F2_median"][~before], y[~before])["mae"],
            "F2_without_bom_whole_period": errors(nobom.median(axis=1), y)["mae"],
            "F2_whole_period": r["scores"]["F2_median"]["mae"],
        }
        r["gauges_mm"] = gauge_mm(c, region)
        res["regions"][region] = r
        out = pd.DataFrame({"valid_date": c.valid_date, "target_risk": y, **f})
        (C.RESULTS / "confirm").mkdir(parents=True, exist_ok=True)
        out.to_csv(C.RESULTS / "confirm" / f"scored_{region}.csv", index=False, float_format="%.4g")

    for name, pv in (("C1", c1), ("C2", c2)):
        adj = holm(pv)
        for region, p in adj.items():
            key = "C1_F2_vs_P" if name == "C1" else "C2_F2_vs_ICON"
            t = res["regions"][region][key]
            t["p_holm"] = p
            t["confirmed"] = bool(t["ci95"][1] < 0 and p < 0.05)
    (C.RESULTS / "confirm" / "results.json").write_text(json.dumps(res, indent=1, default=float))
    return res


if __name__ == "__main__":
    out = run()
    for region, r in out["regions"].items():
        print(region, "C1", r["C1_F2_vs_P"]["confirmed"], "C2", r["C2_F2_vs_ICON"]["confirmed"])
