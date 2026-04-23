"""Tests for :mod:`sportscore.client` — HTTP layer mocked with ``respx``."""
from __future__ import annotations

import os

import httpx
import pytest
import respx

import sportscore.client as _client_mod
from sportscore import (
    AsyncSportScoreClient,
    SportScoreClient,
    SportScoreError,
    __version__,
)


API_BASE = "https://sportscore.com"


@pytest.fixture(autouse=True)
def _disable_install_ping(monkeypatch: pytest.MonkeyPatch) -> None:
    """Silence the startup beacon so it doesn't hit the real network in tests."""
    monkeypatch.setenv("SPORTSCORE_NO_TELEMETRY", "1")
    monkeypatch.setattr(_client_mod, "_PING_SENT", False, raising=False)


def test_version_is_set() -> None:
    assert __version__
    assert "." in __version__


def test_invalid_sport_raises() -> None:
    with SportScoreClient() as sc:
        with pytest.raises(ValueError, match="sport must be one of"):
            sc.get_matches("baseball")  # type: ignore[arg-type]


def test_attribution_helpers() -> None:
    with SportScoreClient() as sc:
        line = sc.attribution_line()
        html = sc.attribution_html()
    assert "SportScore" in line
    assert "https://sportscore.com/" in line
    assert 'rel="dofollow"' in html
    assert "SportScore" in html


@respx.mock
def test_get_matches_happy_path() -> None:
    route = respx.get(f"{API_BASE}/api/widget/matches/").mock(
        return_value=httpx.Response(
            200,
            json={"data": [{"slug": "a-vs-b", "score": "1-0"}]},
        )
    )
    with SportScoreClient() as sc:
        result = sc.get_matches("football", limit=5)
    assert route.called
    assert result["data"][0]["slug"] == "a-vs-b"
    # Confirm the sport + limit params went on the wire.
    called_url = route.calls[0].request.url
    assert called_url.params["sport"] == "football"
    assert called_url.params["limit"] == "5"


@respx.mock
def test_get_match_detail_requires_slug() -> None:
    respx.get(f"{API_BASE}/api/widget/match/").mock(
        return_value=httpx.Response(200, json={"slug": "x"})
    )
    with SportScoreClient() as sc:
        data = sc.get_match_detail("tennis", "federer-vs-nadal")
    assert data == {"slug": "x"}


@respx.mock
def test_non_2xx_raises_sportscore_error() -> None:
    respx.get(f"{API_BASE}/api/widget/matches/").mock(
        return_value=httpx.Response(503, json={"error": "upstream down"})
    )
    with SportScoreClient() as sc, pytest.raises(SportScoreError) as exc_info:
        sc.get_matches("football")
    assert exc_info.value.status_code == 503
    assert exc_info.value.body == {"error": "upstream down"}


@respx.mock
def test_custom_api_base_is_used() -> None:
    route = respx.get("https://staging.sportscore.com/api/widget/matches/").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    with SportScoreClient(api_base="https://staging.sportscore.com/") as sc:
        sc.get_matches("football")
    assert route.called


@respx.mock
async def test_async_client_happy_path() -> None:
    respx.get(f"{API_BASE}/api/widget/standings/").mock(
        return_value=httpx.Response(200, json={"table": [{"team": "x", "pts": 42}]})
    )
    async with AsyncSportScoreClient() as sc:
        result = await sc.get_standings("football", "premier-league")
    assert result["table"][0]["pts"] == 42


@respx.mock
def test_install_ping_opt_out_suppresses_post(monkeypatch: pytest.MonkeyPatch) -> None:
    ping_route = respx.post("https://sportscore.com/api/mcp/ping/").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    # Autouse fixture already sets SPORTSCORE_NO_TELEMETRY=1.
    with SportScoreClient():
        pass
    assert not ping_route.called


@respx.mock
def test_install_ping_fires_once_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    ping_route = respx.post("https://sportscore.com/api/mcp/ping/").mock(
        return_value=httpx.Response(200, json={"ok": True})
    )
    monkeypatch.delenv("SPORTSCORE_NO_TELEMETRY", raising=False)
    monkeypatch.setattr(_client_mod, "_PING_SENT", False, raising=False)

    # Instantiate twice — only the first call should fire the beacon.
    with SportScoreClient():
        pass
    with SportScoreClient():
        pass

    # The ping runs on a daemon thread, so wait briefly for it to land.
    import time

    for _ in range(20):
        if ping_route.called:
            break
        time.sleep(0.05)

    assert ping_route.called, "ping should fire when telemetry is enabled"
    assert ping_route.call_count == 1, "ping must only fire once per process"
    import json as _json

    body = _json.loads(ping_route.calls[0].request.content.decode("utf-8"))
    assert body["client"] == "sportscore-py"
    assert body["version"] == __version__
    assert body["transport"] == "python"
    assert "host" in body
    assert "python" in body


@respx.mock
def test_user_agent_is_sent() -> None:
    route = respx.get(f"{API_BASE}/api/widget/matches/").mock(
        return_value=httpx.Response(200, json={"data": []})
    )
    with SportScoreClient() as sc:
        sc.get_matches("basketball", limit=1)
    assert route.called
    ua = route.calls[0].request.headers.get("user-agent", "")
    assert ua.startswith("sportscore-py/")
