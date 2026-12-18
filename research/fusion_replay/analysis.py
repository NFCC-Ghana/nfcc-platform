"""Score the 2024 fusion replay exactly as ANALYSIS_PLAN.md specifies.

    python -m research.fusion_replay.analysis            # primary (previous_day1)
    python -m research.fusion_replay.analysis strict     # previous_day2 throughout

Writes results/<variant>/results.json and results/<variant>/cases_scored.csv.
"""

import json
import math
import sys

import numpy as np
import pandas as pd
from scipy import stats
from scipy.optimize import lsq_linear
from sklearn.linear_model import LogisticRegression

from . import config as C

ARMS = ["F0_static", "F1_performance", "F2_median", "F3_quality", "F4_stacked", "F5_nwp_mean"]
TAU_DAYS = {"P": 7.0, "nwp": 3.0}


# --- data --------------------------------------------------------------------


def load(variant="primary"):
    tag = "d2" if variant == "strict" else "d1"
    c = pd.read_csv(C.DATA / "cases_2024.csv")
    blocks = {"weight": C.WEIGHT_BLOCK, "calibration": C.CALIBRATION_BLOCK, "test": C.TEST_BLOCK}
    c["block"] = None
    for name, (a, b) in blocks.items():
        c.loc[(c.valid_date >= a) & (c.valid_date <= b), "block"] = name
    X = pd.DataFrame({"P": c["persistence_risk"]})
    for m in C.NWP_MODELS:
        X[m] = c[f"{m}_{tag}_risk"]
    return c, X


def nwp_cols(X):
    return [s for s in X.columns if s != "P"]


# --- fusion ------------------------------------------------------------------


def fit(c, X):
    w = c.block == "weight"
    y = c.target_risk
    mae = {s: float((X.loc[w, s] - y[w]).abs().mean()) for s in X.columns}
    perf = {s: 1.0 / (mae[s] + C.EPS) for s in X.columns}
    full = w & X.notna().all(axis=1)
    A = np.column_stack([np.ones(full.sum()), X.loc[full].values])
    lb = [-np.inf] + [0.0] * X.shape[1]
    sol = lsq_linear(A, y[full].values, bounds=(lb, [np.inf] * (X.shape[1] + 1)))
    stack = {"intercept": float(sol.x[0]), **{s: float(b) for s, b in zip(X.columns, sol.x[1:])}}
    return {"weight_block_mae": mae, "perf_weights": perf, "stack": stack, "stack_fit_days": int(full.sum())}


def freshness(ages):
    tau = pd.Series({s: TAU_DAYS["P"] if s == "P" else TAU_DAYS["nwp"] for s in ages.columns})
    return (1 - ages / tau).clip(lower=0)


def fuse(X, arm, params, ages=None):
    present = X.notna()
    if arm == "F0_static":
        out = X.mean(axis=1)
    elif arm == "F2_median":
        out = X.median(axis=1)
    elif arm == "F5_nwp_mean":
        out = X[nwp_cols(X)].mean(axis=1)
    elif arm in ("F1_performance", "F3_quality"):
        w = pd.DataFrame(np.tile(pd.Series(params["perf_weights"])[X.columns].values, (len(X), 1)),
                         index=X.index, columns=X.columns)
        if arm == "F3_quality" and ages is not None:
            w = w * freshness(ages)
        w = w.where(present, 0.0)
        den = w.sum(axis=1)
        out = (w * X.fillna(0)).sum(axis=1) / den.where(den > 0)
    elif arm == "F4_stacked":
        b = pd.Series({s: params["stack"][s] for s in X.columns})
        total = b.sum()
        bw = pd.DataFrame(np.tile(b.values, (len(X), 1)), index=X.index, columns=X.columns).where(present, 0.0)
        kept = bw.sum(axis=1)
        scale = (total / kept).where(kept > 0)
        out = params["stack"]["intercept"] + (bw * X.fillna(0)).sum(axis=1) * scale
        out = out.where(present.any(axis=1))
    else:
        raise ValueError(arm)
    return out.clip(0, 100)


# --- statistics --------------------------------------------------------------


def block_bootstrap_index(n, rng, block=C.BOOTSTRAP_BLOCK_DAYS):
    starts = rng.integers(0, n - block + 1, size=math.ceil(n / block))
    return np.concatenate([np.arange(s, s + block) for s in starts])[:n]


def paired_test(err_a, err_b, seed=C.SEED):
    """d = |e_a| - |e_b|: mean, 95% moving-block bootstrap CI, DM test."""
    d = (np.abs(err_a) - np.abs(err_b)).dropna().values
    n = len(d)
    rng = np.random.default_rng(seed)
    boots = np.array([d[block_bootstrap_index(n, rng)].mean() for _ in range(C.BOOTSTRAP_RESAMPLES)])
    dc = d - d.mean()
    var = dc @ dc / n
    for k in range(1, C.DM_LAG_DAYS + 1):
        var += 2 * (1 - k / (C.DM_LAG_DAYS + 1)) * (dc[k:] @ dc[:-k]) / n
    dm = d.mean() / math.sqrt(var / n) if var > 0 else 0.0
    return {
        "n": n,
        "mean_diff": float(d.mean()),
        "ci95": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
        "dm_stat": float(dm),
        "p_one_sided_a_better": float(stats.norm.cdf(dm)),
        "p_two_sided": float(2 * stats.norm.sf(abs(dm))),
    }


def errors(pred, y):
    e = pred - y
    ok = e.notna()
    return {
        "n": int(ok.sum()),
        "abstained": int((~ok).sum()),
        "mae": float(e[ok].abs().mean()) if ok.any() else None,
        "rmse": float(np.sqrt((e[ok] ** 2).mean())) if ok.any() else None,
        "bias": float(e[ok].mean()) if ok.any() else None,
    }


def holm(pvals):
    order = sorted(pvals, key=pvals.get)
    adj, running = {}, 0.0
    for i, k in enumerate(order):
        running = max(running, min(1.0, (len(order) - i) * pvals[k]))
        adj[k] = running
    return adj


# --- intervals and probabilities ---------------------------------------------


def conformal(pred, y, calib, test):
    res = (y[calib] - pred[calib]).abs().dropna().sort_values().values
    n = len(res)
    k = math.ceil((n + 1) * (1 - C.ALPHA))
    q = float(res[min(k, n) - 1])
    lo, hi = (pred - q).clip(0, 100), (pred + q).clip(0, 100)
    yt, lt, ht = y[test], lo[test], hi[test]
    inside = ((yt >= lt) & (yt <= ht)).astype(float)
    m = len(inside)
    hits = int(inside.sum())
    cp = [float(stats.beta.ppf(0.025, hits, m - hits + 1)) if hits else 0.0,
          float(stats.beta.ppf(0.975, hits + 1, m - hits)) if hits < m else 1.0]
    rng = np.random.default_rng(C.SEED)
    v = inside.values
    boots = [v[block_bootstrap_index(m, rng)].mean() for _ in range(C.BOOTSTRAP_RESAMPLES)]
    a = C.ALPHA
    iscore = (ht - lt) + (2 / a) * (lt - yt).clip(lower=0) + (2 / a) * (yt - ht).clip(lower=0)
    event = yt >= C.EVENT_RISK
    cov = float(inside.mean())
    return {
        "calibration_n": n,
        "rank_used": k,
        "half_width_q": q,
        "coverage": cov,
        "coverage_clopper_pearson": cp,
        "coverage_block_bootstrap": [float(np.percentile(boots, 2.5)), float(np.percentile(boots, 97.5))],
        "within_tolerance": abs(cov - (1 - a)) <= C.COVERAGE_TOLERANCE,
        "mean_width": float((ht - lt).mean()),
        "median_width": float((ht - lt).median()),
        "interval_score": float(iscore.mean()),
        "coverage_event_days": float(inside[event].mean()) if event.any() else None,
        "event_days": int(event.sum()),
        "coverage_other_days": float(inside[~event].mean()),
        "coverage_calibration_block": float(((y[calib] >= lo[calib]) & (y[calib] <= hi[calib])).mean()),
    }


def probability(pred, y, c, cut):
    E = (y >= cut).astype(int)
    calib = c.block == "calibration"
    fit_mask = calib if E[calib].sum() >= 5 else c.block.isin(["weight", "calibration"])
    fit_mask = fit_mask & pred.notna()
    lr = LogisticRegression(C=1e6, max_iter=1000).fit(pred[fit_mask].values.reshape(-1, 1), E[fit_mask])
    test = (c.block == "test") & pred.notna()
    p = pd.Series(lr.predict_proba(pred[test].values.reshape(-1, 1))[:, 1], index=pred[test].index)
    e = E[test]
    bs = float(((p - e) ** 2).mean())
    clim = float(E[c.block.isin(["weight", "calibration"])].mean())
    bs_clim = float(((clim - e) ** 2).mean())
    out = {
        "cut": cut,
        "fit_on": "calibration" if fit_mask.equals(calib & pred.notna()) else "weight+calibration",
        "fit_events": int(E[fit_mask].sum()),
        "test_events": int(e.sum()),
        "test_n": int(len(e)),
        "brier": bs,
        "brier_climatology": bs_clim,
        "bss": 1 - bs / bs_clim if bs_clim > 0 else None,
        "brier_raw_score_over_100": float(((pred[test] / 100 - e) ** 2).mean()),
    }
    if e.sum() >= 2 and e.sum() < len(e):
        eps = 1e-6
        logit = np.log(p.clip(eps, 1 - eps) / (1 - p.clip(eps, 1 - eps))).values.reshape(-1, 1)
        cal = LogisticRegression(C=1e6, max_iter=1000).fit(logit, e)
        out["calibration_intercept"] = float(cal.intercept_[0])
        out["calibration_slope"] = float(cal.coef_[0][0])
    bins = pd.qcut(p.rank(method="first"), 5, labels=False)
    rng = np.random.default_rng(C.SEED)
    rel = []
    for b in range(5):
        pb, eb = p[bins == b], e[bins == b]
        sims = rng.binomial(1, np.tile(pb.values, (C.BOOTSTRAP_RESAMPLES, 1))).mean(axis=1)
        rel.append({"mean_p": float(pb.mean()), "observed": float(eb.mean()), "n": int(len(pb)),
                    "consistency_5_95": [float(np.percentile(sims, 5)), float(np.percentile(sims, 95))]})
    out["reliability"] = rel
    return out


# --- gauges ------------------------------------------------------------------


def gauge_check(preds, c, block_mask):
    g = c[[f"gauge_{s}_mm" for s in C.GAUGES]]
    ok = block_mask & g.notna().any(axis=1)
    gmm = g[ok].mean(axis=1)
    heavy = (g[ok] >= C.GAUGE_EVENT_MM).any(axis=1)
    out = {"days": int(ok.sum()), "heavy_days": int(heavy.sum())}
    for name, pr in preds.items():
        r = pr[ok]
        valid = r.notna()
        warn = r[valid] >= C.EVENT_RISK
        h = heavy[valid]
        hits = int((warn & h).sum())
        out[name] = {
            "spearman": float(stats.spearmanr(r[valid], gmm[valid]).statistic) if valid.sum() > 2 else None,
            "pod": hits / int(h.sum()) if h.sum() else None,
            "far": int((warn & ~h).sum()) / int(warn.sum()) if warn.sum() else None,
            "warnings": int(warn.sum()),
        }
    return out


# --- failure scenarios -------------------------------------------------------


def scenario(c, X, params, name, rng=None, p_missing=None, delta=None):
    test = c.block == "test"
    Xs = X.copy()
    ages = pd.DataFrame(0.0, index=X.index, columns=X.columns)
    tidx = np.flatnonzero(test.values)
    ranked = sorted(nwp_cols(X), key=params["weight_block_mae"].get)
    best_nwp = ranked[0]
    if name == "M1":
        last = X["P"].iloc[tidx[0] - 1]
        Xs.loc[test, "P"] = last
        ages.loc[test, "P"] = np.arange(1, len(tidx) + 1)
    elif name == "M2":
        Xs.loc[test, ranked[:4]] = np.nan
    elif name == "SC14":
        Xs.loc[test, "P"] = X["P"].shift(14)[test]
        ages.loc[test, "P"] = 14
    elif name.startswith("CB"):
        Xs.loc[test, best_nwp] = (X.loc[test, best_nwp] + delta).clip(0, 100)
    elif name == "I":
        mask = rng.random((len(tidx), X.shape[1])) < p_missing
        block = Xs.loc[test].mask(mask)
        Xs.loc[test] = block
    elif name == "ALL_MISSING":
        Xs.loc[test] = np.nan
    return Xs, ages


def run(variant="primary"):
    c, X = load(variant)
    y = c.target_risk
    params = fit(c, X)
    calib, test = c.block == "calibration", c.block == "test"
    out = {"variant": variant, "params": params, "blocks": c.block.value_counts().to_dict()}

    preds = {s: X[s] for s in X.columns}
    preds.update({a: fuse(X, a, params) for a in ARMS})
    out["scores"] = {
        blk: {k: errors(v[c.block == blk], y[c.block == blk]) for k, v in preds.items()}
        for blk in ("weight", "calibration", "test")
    }

    # H1: selection on the calibration block only.
    best_src = min(X.columns, key=lambda s: out["scores"]["calibration"][s]["mae"])
    best_arm = min(ARMS, key=lambda a: out["scores"]["calibration"][a]["mae"])
    h1 = paired_test(preds[best_arm][test] - y[test], preds[best_src][test] - y[test])
    lower = out["scores"]["test"][best_arm]["mae"] < out["scores"]["test"][best_src]["mae"]
    h1["verdict"] = ("supported" if lower and h1["ci95"][1] < 0 else "directional" if lower else "not supported")
    out["H1"] = {"best_single_source": best_src, "best_fusion_arm": best_arm, **h1}
    out["H1_all_arms_vs_best_source"] = {
        a: paired_test(preds[a][test] - y[test], preds[best_src][test] - y[test]) for a in ARMS
    }

    # H2: four primary failure scenarios, F3 vs F0, no refitting.
    h2, pvals = {}, {}
    for name, kw in [("M1", {}), ("M2", {}), ("SC14", {}), ("CB30", {"delta": 30})]:
        Xs, ages = scenario(c, X, params, name, **kw)
        f3 = fuse(Xs, "F3_quality", params, ages)
        f0 = fuse(Xs, "F0_static", params)
        res = paired_test(f3[test] - y[test], f0[test] - y[test])
        res["arms"] = {a: errors(fuse(Xs, a, params, ages)[test], y[test]) for a in ARMS}
        h2[name] = res
        pvals[name] = res["p_one_sided_a_better"]
    for name, p in holm(pvals).items():
        h2[name]["p_holm"] = p
        h2[name]["supported"] = bool(h2[name]["mean_diff"] < 0 and p < 0.05)
    out["H2"] = h2

    # H3 and probabilities, around the H1 arm and static fusion.
    out["H3"] = {a: conformal(preds[a], y, calib, test) for a in dict.fromkeys([best_arm, "F0_static"])}
    out["probability"] = {
        cut: probability(preds[best_arm], y, c, cut) for cut in (C.EVENT_RISK, *C.EVENT_RISK_SENSITIVITY)
    }
    out["gauges"] = {"test": gauge_check(preds, c, test), "all_blocks": gauge_check(preds, c, c.block.notna())}

    # Exploratory.
    expl = {}
    rng = np.random.default_rng(C.SEED)
    for p in (0.1, 0.3, 0.5):
        rows = []
        for _ in range(C.REPLICATES):
            Xs, ages = scenario(c, X, params, "I", rng=rng, p_missing=p)
            f3, f0 = fuse(Xs, "F3_quality", params, ages), fuse(Xs, "F0_static", params)
            rows.append((errors(f3[test], y[test])["mae"], errors(f0[test], y[test])["mae"],
                         int(f3[test].isna().sum())))
        a = np.array(rows, float)
        expl[f"I{p}"] = {
            "F3_mae_median_2.5_97.5": np.percentile(a[:, 0], [50, 2.5, 97.5]).tolist(),
            "F0_mae_median_2.5_97.5": np.percentile(a[:, 1], [50, 2.5, 97.5]).tolist(),
            "share_F3_better": float((a[:, 0] < a[:, 1]).mean()),
            "mean_abstentions": float(a[:, 2].mean()),
        }
    for d in (-30, -15, 15):
        Xs, ages = scenario(c, X, params, "CB", delta=d)
        expl[f"CB{d:+d}"] = {a: errors(fuse(Xs, a, params, ages)[test], y[test]) for a in ARMS}
    Xs, ages = scenario(c, X, params, "ALL_MISSING")
    expl["ALL_MISSING"] = {a: errors(fuse(Xs, a, params, ages)[test], y[test]) for a in ARMS}
    if variant == "primary":
        _, X2 = load("strict")
        X2.loc[~test] = X.loc[~test]
        ages = pd.DataFrame(0.0, index=X.index, columns=X.columns)
        ages.loc[test, nwp_cols(X)] = 1
        expl["SO1"] = {a: errors(fuse(X2, a, params, ages)[test], y[test]) for a in ARMS}
    month = c.valid_date.str[:7]
    expl["by_month_test"] = {
        m: {k: errors(v[test & (month == m)], y[test & (month == m)])["mae"]
            for k, v in preds.items()}
        for m in sorted(month[test].unique())
    }
    out["exploratory"] = expl

    dest = C.RESULTS / variant
    dest.mkdir(parents=True, exist_ok=True)
    (dest / "results.json").write_text(json.dumps(out, indent=1, default=float))
    scored = c[["valid_date", "block", "target_risk", "target_mm"]].copy()
    for k, v in preds.items():
        scored[k] = v
    scored.to_csv(dest / "cases_scored.csv", index=False, float_format="%.4g")
    return out


if __name__ == "__main__":
    res = run(sys.argv[1] if len(sys.argv) > 1 else "primary")
    print(json.dumps({k: res[k] for k in ("H1",)}, indent=1, default=float))
