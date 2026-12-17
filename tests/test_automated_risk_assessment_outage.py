"""The 3-hourly job must fail when the API is down or a district goes
unassessed. On 14-17 Dec 2026 the API returned 503 for every call (billing
closed) and the job stayed green, because 18 failures never reached the old
threshold of 27."""

from unittest.mock import MagicMock, patch

import requests

import scripts.automated_risk_assessment as script


def _resp(status=200, payload=None):
    r = MagicMock()
    r.status_code = status
    r.text = "" if status == 200 else "Service Unavailable"
    r.json.return_value = payload or {"queued": False, "score": 10}
    if status >= 400:
        r.raise_for_status.side_effect = requests.HTTPError(f"{status} Server Error")
    else:
        r.raise_for_status.return_value = None
    return r


def _signals(forecast=12.0, antecedent=None, fluvial=None):
    return (
        patch.object(script, "get_forecast_precipitation", return_value=forecast),
        patch.object(script, "get_antecedent_precipitation", return_value=antecedent),
        patch.object(
            script, "get_observed_past_precipitation", return_value=antecedent
        ),
        patch.object(script, "get_fluvial_risk", return_value=fluvial),
    )


def test_total_api_outage_fails_the_run():
    a, b, c, d = _signals(forecast=12.0, antecedent=30.0)
    with a, b, c, d, patch("requests.post", return_value=_resp(503)):
        assert script.run("https://fake-api.example") == 1


def test_one_district_unassessed_fails_the_run():
    first = next(iter(script.DISTRICT_COORDS))

    def post(url, **kw):
        if url.endswith("/v1/alerts/assess") and kw["json"].get("location") == first:
            return _resp(503)
        return _resp(200)

    a, b, c, d = _signals()
    with a, b, c, d, patch("requests.post", side_effect=post):
        assert script.run("https://fake-api.example") == 1


def test_district_with_no_signal_at_all_fails_the_run():
    a, b, c, d = _signals(forecast=None, antecedent=None, fluvial=None)
    with a, b, c, d, patch("requests.post", return_value=_resp(200)):
        assert script.run("https://fake-api.example") == 1


def test_healthy_run_passes():
    a, b, c, d = _signals()
    with a, b, c, d, patch("requests.post", return_value=_resp(200)):
        assert script.run("https://fake-api.example") == 0


def test_health_check_reports_outage():
    with (
        patch("requests.get", return_value=_resp(503)),
        patch.object(script.time, "sleep"),
    ):
        assert script.api_is_healthy("https://fake-api.example") is False
    with (
        patch("requests.get", side_effect=requests.ConnectionError("dns")),
        patch.object(script.time, "sleep"),
    ):
        assert script.api_is_healthy("https://fake-api.example") is False
    with patch("requests.get", return_value=_resp(200)):
        assert script.api_is_healthy("https://fake-api.example") is True


def test_main_stops_before_assessing_when_api_is_down():
    with (
        patch("requests.get", return_value=_resp(503)),
        patch.object(script.time, "sleep"),
        patch.object(script, "run") as run,
        patch("sys.argv", ["x", "--api-url", "https://fake-api.example"]),
    ):
        assert script.main() == 1
        run.assert_not_called()


def test_health_check_waits_for_a_cold_start():
    """The service sleeps when idle; the first call may time out while it
    starts and restores its databases."""
    seq = [requests.ReadTimeout("starting"), _resp(200)]
    with patch("requests.get", side_effect=seq), patch.object(script.time, "sleep"):
        assert script.api_is_healthy("https://fake-api.example") is True
