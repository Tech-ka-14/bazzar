"""OpenAlgo fallback: dotenv loading, REST payloads and response normalisation."""

from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Any

import pytest
import requests

from backend.providers.base import ProviderCapabilityError
from backend.providers.openalgo import (
    CredentialsNotConfigured,
    OpenAlgoClient,
    OpenAlgoProvider,
    load_dotenv,
    normalize_history,
)


def test_load_dotenv_parses_quotes_and_preserves_environment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / ".env"
    path.write_text(
        "# comment\nOPENALGO_API_KEY='from-file'\nOPENALGO_BASE_URL=\"http://broker/\"\n"
        "not-a-setting\nEMPTY=\n"
    )
    monkeypatch.setenv("OPENALGO_API_KEY", "from-environment")
    monkeypatch.delenv("OPENALGO_BASE_URL", raising=False)

    assert load_dotenv(str(path)) == {
        "OPENALGO_API_KEY": "from-file",
        "OPENALGO_BASE_URL": "http://broker/",
        "EMPTY": "",
    }
    assert load_dotenv(str(tmp_path / "missing")) == {}
    import os

    assert os.environ["OPENALGO_API_KEY"] == "from-environment"
    assert os.environ["OPENALGO_BASE_URL"] == "http://broker/"


def test_client_requires_api_key(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("OPENALGO_API_KEY", raising=False)
    with pytest.raises(CredentialsNotConfigured, match="OPENALGO_API_KEY"):
        OpenAlgoClient(env_path=str(tmp_path / "missing"))


class FakeResponse:
    def __init__(self, payload: Any, status: int = 200) -> None:
        self.payload = payload
        self.status = status

    def raise_for_status(self) -> None:
        if self.status >= 400:
            raise requests.HTTPError(f"HTTP {self.status}")

    def json(self) -> Any:
        return self.payload


class FakeSession:
    def __init__(self, response: FakeResponse) -> None:
        self.response = response
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, **kwargs: Any) -> FakeResponse:
        self.calls.append({"url": url, **kwargs})
        return self.response


def _client(session: FakeSession) -> OpenAlgoClient:
    client = OpenAlgoClient(
        base_url="http://broker.invalid/", api_key="test-key", requests_per_minute=60
    )
    client._session = session
    client._bucket.acquire = lambda: None
    return client


def test_rest_methods_use_expected_daily_payloads() -> None:
    session = FakeSession(FakeResponse({"status": "success", "data": []}))
    client = _client(session)

    assert client.history("INFY", "NSE", "2025-01-01", "2025-01-31")["data"] == []
    client.quotes("INFY", "NSE")
    client.search("infosys")

    assert session.calls[0]["url"] == "http://broker.invalid/api/v1/history"
    assert session.calls[0]["json"] == {
        "apikey": "test-key",
        "symbol": "INFY",
        "exchange": "NSE",
        "interval": "D",
        "start_date": "2025-01-01",
        "end_date": "2025-01-31",
    }
    assert session.calls[1]["url"].endswith("/api/v1/quotes")
    assert session.calls[2]["json"]["query"] == "infosys"
    assert all(call["timeout"] == 30 for call in session.calls)


def test_http_errors_are_not_silently_converted_to_bars() -> None:
    client = _client(FakeSession(FakeResponse({}, status=503)))
    with pytest.raises(requests.HTTPError, match="503"):
        client.history("INFY", "NSE", "2025-01-01", "2025-01-02")


def test_normalize_history_supports_recorded_response_shapes() -> None:
    list_payload = {
        "status": "success",
        "data": [
            {
                "timestamp": "2025-01-07T15:30:00",
                "open": 10,
                "high": 12,
                "low": 9,
                "close": "11",
                "volume": "20",
            },
            {
                "timestamp": "2025-01-06",
                "open": 9,
                "high": 12,
                "low": 8,
                "close": 10,
                "volume": None,
            },
            {
                "timestamp": "bad",
                "open": None,
                "high": None,
                "low": None,
                "close": "not-numeric",
                "volume": None,
            },
        ],
    }
    assert normalize_history(list_payload) == [
        {
            "date": "2025-01-06",
            "open": 9.0,
            "high": 12.0,
            "low": 8.0,
            "close": 10.0,
            "volume": None,
        },
        {
            "date": "2025-01-07",
            "open": 10.0,
            "high": 12.0,
            "low": 9.0,
            "close": 11.0,
            "volume": 20,
        },
    ]

    columnar = {
        "data": {
            "time": [0, 1_700_000_000_000],
            "close": [1.5, 2.5],
            "volume": [None, 10],
        }
    }
    assert normalize_history(columnar) == [
        {
            "date": "1970-01-01",
            "open": None,
            "high": None,
            "low": None,
            "close": 1.5,
            "volume": None,
        },
        {
            "date": dt.datetime.fromtimestamp(1_700_000_000, tz=dt.UTC).date().isoformat(),
            "open": None,
            "high": None,
            "low": None,
            "close": 2.5,
            "volume": 10,
        },
    ]

    split = {"data": {"columns": ["date", "close"], "data": [["2025-01-08", 12]]}}
    assert normalize_history(split)[0]["date"] == "2025-01-08"


@pytest.mark.parametrize(
    "payload",
    [None, [], {"status": "error", "data": [{"date": "2025-01-06", "close": 1}]}, {"data": [1]}],
)
def test_normalize_history_rejects_unknown_or_error_shapes(payload: Any) -> None:
    assert normalize_history(payload) == []


class FakeProviderClient:
    def history(self, *args: Any) -> dict[str, Any]:
        return {"data": [{"date": "2025-01-06", "close": 10}]}

    def quotes(self, symbol: str, exchange: str) -> dict[str, Any]:
        values = {
            "GOOD": {"data": {"ltp": "12.5"}},
            "FALLBACK": {"close": 13.5},
            "BAD": {"data": {"ltp": "not-a-number"}},
        }
        return values[symbol]


def test_provider_quotes_preserve_missing_values_and_capabilities() -> None:
    provider = OpenAlgoProvider(client=FakeProviderClient())
    assert provider.history_daily("INFY", "NSE", "2025-01-01", "2025-01-06")[0]["close"] == 10
    quotes = provider.quotes([("GOOD", "NSE"), ("FALLBACK", "NSE"), ("BAD", "NSE")])
    assert quotes["GOOD"].last_price == 12.5
    assert quotes["FALLBACK"].last_price == 13.5
    assert quotes["BAD"].last_price is None
    with pytest.raises(ProviderCapabilityError):
        provider.instruments("NSE")
