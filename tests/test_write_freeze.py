"""Write freeze during deploys (src/api/maintenance.py).

On 17 Dec 2026 a deploy lost three writes: the old revision accepted them
after the new revision had restored the databases from the replica."""

from unittest.mock import MagicMock, patch

import requests
from fastapi.testclient import TestClient

import src.api.main as main
import src.api.maintenance as m


def _fresh():
    m._cache.update(checked_at=0.0, frozen=False)
    m._token.update(value="t", expires_at=10**12)


def _gcs(status):
    r = MagicMock()
    r.status_code = status
    r.raise_for_status.side_effect = (
        requests.HTTPError(str(status)) if status >= 400 and status != 404 else None
    )
    return r


def test_flag_present_freezes_writes_in_production(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    _fresh()
    with patch.object(m.requests, "get", return_value=_gcs(200)):
        assert m.writes_frozen() is True


def test_no_flag_allows_writes(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    _fresh()
    with patch.object(m.requests, "get", return_value=_gcs(404)):
        assert m.writes_frozen() is False


def test_a_failing_check_never_blocks_the_service(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    _fresh()
    with patch.object(m.requests, "get", side_effect=requests.ConnectionError("x")):
        assert m.writes_frozen() is False
    _fresh()
    with patch.object(m.requests, "get", return_value=_gcs(500)):
        assert m.writes_frozen() is False


def test_outside_production_never_frozen(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "development")
    _fresh()
    with patch.object(m.requests, "get") as get:
        assert m.writes_frozen() is False
        get.assert_not_called()


def test_result_is_cached(monkeypatch):
    monkeypatch.setenv("ENVIRONMENT", "production")
    _fresh()
    with patch.object(m.requests, "get", return_value=_gcs(200)) as get:
        m.writes_frozen()
        m.writes_frozen()
        assert get.call_count == 1


def test_middleware_refuses_writes_but_serves_reads():
    client = TestClient(main.app)
    with patch.object(main, "writes_frozen", return_value=True):
        r = client.post("/v1/alerts/assess", json={})
        assert r.status_code == 503
        assert r.headers["Retry-After"] == "60"
        assert client.get("/health").status_code == 200
    with patch.object(main, "writes_frozen", return_value=False):
        assert client.post("/v1/alerts/assess", json={}).status_code != 503
