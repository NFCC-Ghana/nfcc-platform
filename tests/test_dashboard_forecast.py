"""Dashboard forecast lookups: fast endpoint, failures never cached,
never turned into 0 mm."""

from unittest.mock import patch

import pytest

dashboard = pytest.importorskip("hackathon.app.pages.dashboard")


@pytest.fixture(autouse=True)
def _clear_cache():
    dashboard._cached_forecast_24h_mm.clear()
    yield
    dashboard._cached_forecast_24h_mm.clear()


def test_uses_forecast_only_endpoint():
    with patch.object(dashboard, "call_api", return_value={"forecast_24h_mm": 3.2}) as api:
        assert dashboard._live_forecast_24h_mm("Cape Coast") == 3.2
    endpoint, method = api.call_args.args[:2]
    assert endpoint.startswith("/v1/districts/Cape%20Coast/forecast") and method == "GET"


def test_failure_is_not_cached():
    with patch.object(dashboard, "call_api", return_value={}):
        assert dashboard._live_forecast_24h_mm("Tema") is None
    with patch.object(dashboard, "call_api", return_value={"forecast_24h_mm": 1.1}):
        assert dashboard._live_forecast_24h_mm("Tema") == 1.1


def test_unavailable_forecast_raises_instead_of_zero_mm():
    with patch.object(dashboard, "call_api", return_value={}):
        with pytest.raises(RuntimeError):
            dashboard.weather_forecast_24h("Ho")
