"""Checks of the fusion-replay code on made-up data (no real outcomes)."""

import numpy as np
import pandas as pd
import pytest

# Research-only dependency (requirements-research.txt); the platform CI
# does not install it, so these checks run locally and skip there.
pytest.importorskip("scipy")

from research.fusion_replay import analysis as A  # noqa: E402
from research.fusion_replay.risk import forecast_risk, observed_risk, risk_index  # noqa: E402


def test_risk_index_matches_notebook_formula():
    # 15 mm, 3-day 30 mm, z = 1.5 -> 20 + 17.5 + 12.5
    assert risk_index(15, 30, 1.5) == pytest.approx(50.0)
    assert risk_index(500, 1000, 10) == 100.0
    assert risk_index(0, 0, -2) == 0.0


def test_forecast_risk_scores_like_an_observed_day():
    rain = np.r_[np.zeros(28), 2.0, 5.0, 12.0]
    # Forecasting day 30 with its true value gives that day's observed risk.
    assert forecast_risk(rain, 29, 12.0) == pytest.approx(observed_risk(rain, 30))
    assert np.isnan(forecast_risk(rain, 29, np.nan))


def _params(cols):
    return {
        "perf_weights": {s: 1.0 for s in cols} | {"P": 3.0},
        "stack": {"intercept": 2.0, **{s: 0.5 for s in cols}},
        "weight_block_mae": {s: i for i, s in enumerate(cols)},
    }


def test_fusion_arms_and_missing_sources():
    X = pd.DataFrame({"P": [10.0, np.nan, np.nan], "m1": [20.0, 30.0, np.nan], "m2": [30.0, 50.0, np.nan]})
    p = _params(X.columns)
    assert A.fuse(X, "F0_static", p).tolist()[:2] == [20.0, 40.0]
    f1 = A.fuse(X, "F1_performance", p)
    assert f1[0] == pytest.approx((3 * 10 + 20 + 30) / 5)
    assert np.isnan(f1[2])  # nothing present: abstain, never 0
    assert A.fuse(X, "F2_median", p)[0] == 20.0
    assert A.fuse(X, "F5_nwp_mean", p)[0] == 25.0
    # Stacking: coefficients of missing sources are redistributed.
    f4 = A.fuse(X, "F4_stacked", p)
    assert f4[0] == pytest.approx(2 + 0.5 * 60)
    assert f4[1] == pytest.approx(2 + 0.75 * 80)
    assert np.isnan(f4[2])


def test_quality_weights_fade_with_age():
    X = pd.DataFrame({"P": [80.0, 80.0], "m1": [20.0, 20.0]})
    p = _params(X.columns)
    ages = pd.DataFrame({"P": [0.0, 7.0], "m1": [0.0, 0.0]})
    f3 = A.fuse(X, "F3_quality", p, ages)
    assert f3[0] == pytest.approx((3 * 80 + 20) / 4)
    assert f3[1] == pytest.approx(20.0)  # P at its 7-day limit has no weight


def test_conformal_uses_the_57th_of_62_residuals():
    idx = pd.RangeIndex(62 + 10)
    y = pd.Series(50.0, index=idx)
    pred = y.copy()
    pred[:62] = 50 + np.arange(1, 63)  # residuals 1..62
    calib = pd.Series(idx < 62, index=idx)
    out = A.conformal(pred, y, calib, ~calib)
    assert out["rank_used"] == 57
    assert out["half_width_q"] == 57
    assert out["coverage"] == 1.0


def test_paired_test_sign_and_holm():
    rng = np.random.default_rng(0)
    e_b = pd.Series(rng.normal(0, 10, 120))
    e_a = e_b * 0.5
    res = A.paired_test(e_a, e_b)
    assert res["mean_diff"] < 0 and res["ci95"][1] < 0
    assert res["p_one_sided_a_better"] < 0.05
    adj = A.holm({"a": 0.01, "b": 0.02, "c": 0.04, "d": 0.5})
    assert adj == pytest.approx({"a": 0.04, "b": 0.06, "c": 0.08, "d": 0.5})
