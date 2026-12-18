"""The live rain forecast is the median of eight global models.

research/fusion_replay/CONFIRMATION_PLAN.md decided this switch before
the 2025-2026 confirmation was scored; results/confirm/results.json is
the evidence. These tests pin how missing models are handled.
"""

from unittest.mock import MagicMock, patch

from src.hydrology.weather_forecast import (
    RAIN_MODELS,
    WeatherForecastEngine,
    median_window_total,
)


def _flat(mm_per_hour, hours=72):
    return [mm_per_hour] * hours


def test_median_ignores_missing_models_instead_of_counting_zero():
    rain = {"a": _flat(1.0), "b": _flat(2.0), "c": _flat(3.0), "bom": [None] * 72}
    assert median_window_total(rain, 0, 24) == (48.0, 3)


def test_even_count_takes_mean_of_middle_two():
    rain = {k: _flat(v) for k, v in zip("abcd", (0.0, 1.0, 2.0, 10.0))}
    assert median_window_total(rain, 0, 24) == (36.0, 4)


def test_too_few_models_gives_no_median():
    rain = {"a": _flat(1.0), "b": _flat(2.0), "c": [None] * 72}
    assert median_window_total(rain, 0, 24) == (None, 0)


def test_partial_window_drops_that_model():
    gappy = _flat(5.0)
    gappy[30] = None
    rain = {"a": _flat(1.0), "b": _flat(1.0), "c": _flat(1.0), "d": gappy}
    assert median_window_total(rain, 0, 24)[1] == 4
    assert median_window_total(rain, 24, 48)[1] == 3


def _response(payload):
    r = MagicMock(status_code=200)
    r.json.return_value = payload
    return r


def _best_match(mm_per_hour):
    return {
        "hourly": {"precipitation": _flat(mm_per_hour), "precipitation_probability": [50] * 72},
        "current": {"temperature_2m": 27.0, "weather_code": 3, "is_day": 1, "precipitation": 0},
    }


def test_forecast_uses_median_when_models_available():
    models = {f"precipitation_{m}": _flat(float(i)) for i, m in enumerate(RAIN_MODELS)}
    models["precipitation_bom_access_global"] = [None] * 72
    with patch(
        "src.hydrology.weather_forecast.requests.get",
        side_effect=[_response(_best_match(9.0)), _response({"hourly": models})],
    ):
        f = WeatherForecastEngine().get_forecast(5.6, -0.2, 72)
    # seven models at 0..6 mm/h -> median 3 mm/h
    assert f["rain_method"] == "multi-model median"
    assert f["rain_models_used"] == 7
    assert f["24h"] == 72.0 and f["72h"] == 216.0
    assert f["cumulative_6h"]["6"] == 18.0
    assert [d["rainfall_mm"] for d in f["daily"]] == [72.0, 72.0, 72.0]
    assert f["source"] == "open-meteo"


def test_forecast_falls_back_to_best_match_when_model_request_fails():
    bad = MagicMock(status_code=500)
    with patch(
        "src.hydrology.weather_forecast.requests.get",
        side_effect=[_response(_best_match(0.5)), bad],
    ):
        f = WeatherForecastEngine().get_forecast(5.6, -0.2, 72)
    assert f["rain_method"] == "best_match"
    assert f["24h"] == 12.0
    assert f["source"] == "open-meteo"
