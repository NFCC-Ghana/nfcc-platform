"""The 0-100 rainfall risk index used as the replay's scale and target.

Same formula as the platform's original CHIRPS analysis
(notebooks/chirps_analysis.ipynb, "Flood-Risk Scoring"; tested in
tests/unit/test_flood_risk_scoring.py):

    risk = min(P / 30 * 40, 40) + min(R3 / 60 * 35, 35) + min(max(z, 0) / 3 * 25, 25)

P is the day's rainfall (mm), R3 the 3-day total ending that day, and z
the day's rainfall standardised by the mean and sample standard deviation
of the 30 days ending that day (the day included). One stated deviation:
when those 30 days have zero spread the notebook's z is undefined (0/0);
here it is 0.
"""

import numpy as np


def risk_index(p, r3, z):
    p, r3, z = np.asarray(p, float), np.asarray(r3, float), np.asarray(z, float)
    score = (
        np.minimum(p / 30 * 40, 40)
        + np.minimum(r3 / 60 * 35, 35)
        + np.minimum(np.maximum(z, 0) / 3 * 25, 25)
    )
    return np.clip(score, 0, 100)


def zscore(value, window):
    """z of `value` against `window` (30 values, `value` already in it)."""
    window = np.asarray(window, float)
    sd = window.std(ddof=1)
    return 0.0 if not np.isfinite(sd) or sd == 0 else (value - window.mean()) / sd


def observed_risk(series, i):
    """Risk of day i of a daily rainfall series (needs i >= 29)."""
    p = series[i]
    return float(risk_index(p, series[i - 2 : i + 1].sum(), zscore(p, series[i - 29 : i + 1])))


def forecast_risk(series, t, p_forecast):
    """Risk of day t+1 from a rainfall forecast, using only data to day t.

    R3 adds the observed rain of days t-1 and t; the z window is the 29
    observed days ending on t plus the forecast itself, so the forecast is
    scored exactly as the observed day would be.
    """
    if p_forecast is None or not np.isfinite(p_forecast):
        return np.nan
    r3 = series[t - 1] + series[t] + p_forecast
    window = np.append(series[t - 28 : t + 1], p_forecast)
    return float(risk_index(p_forecast, r3, zscore(p_forecast, window)))
