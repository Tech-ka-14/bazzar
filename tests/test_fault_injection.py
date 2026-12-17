"""P10-B: offline fault injection across providers, sources, DB and scheduler.

Every scenario uses an in-process fake or monkeypatch: no credentials, wall-clock
backoff, or network access. The assertions cover both the visible failure and
its durability contract (rows, checkpoints, ingestion/scheduler audit).
"""

from __future__ import annotations

import datetime as dt
import json
import time
import types
from pathlib import Path
from typing import Any

import duckdb
import pytest
import requests
from fastapi.testclient import TestClient
from kiteconnect import exceptions as kite_exc

from backend import fetch_daily, kite_auth, scheduler
from backend.db import get_connection, initialize_database
from backend.fetch_daily import JOB, get_checkpoint
from backend.providers.base import ProviderError
from backend.providers.kite import KiteAuthRequired, KiteProvider
from backend.sources import intl, mospi, nse_open, sync_all

FIXTURES = Path(__file__).parent / "fixtures"
DAY = "2025-01-06"


def _candle(close: float = 100.0) -> dict[str, Any]:
    return {
        "date": dt.datetime(2025, 1, 6, 15, 30),
        "open": close,
        "high": close + 2,
        "low": close - 2,
        "close": close,
        "volume": 100,
    }


class FakeKiteClient:
    def __init__(self) -> None:
        self.failures: dict[int, list[Exception]] = {}
        self.calls: list[int] = []

    def historical_data(self, token: int, *args: Any, **kwargs: Any) -> list[dict[str, Any]]:
        self.calls.append(token)
        failures = self.failures.get(token)
        if failures:
            raise failures.pop(0)
        return [_candle(100.0 + token)]


class FakeResponse:
    def __init__(self, payload: Any = "", status_code: int = 200) -> None:
        self.status_code = status_code
        self._payload = payload
        self.text = payload if isinstance(payload, str) else json.dumps(payload)
        self.content = self.text.encode()

    def json(self) -> Any:
        if isinstance(self._payload, str):
            return json.loads(self._payload)
        return self._payload

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            raise requests.HTTPError(f"HTTP {self.status_code}")


class FakeSession:
    def __init__(self, responses: list[FakeResponse]) -> None:
        self.headers: dict[str, str] = {}
        self.responses = list(responses)

    def get(self, url: str, **kwargs: Any) -> FakeResponse:
        return self.responses.pop(0)


@pytest.fixture()
def fetch_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    initialize_database()
    con = get_connection()
    try:
        con.executemany(
            "INSERT INTO securities (symbol, name, exchange, instrument_type, isin, active)"
            " VALUES (?, ?, 'NSE', 'EQ', NULL, TRUE)",
            [("ALPHA", "Alpha"), ("BRAVO", "Bravo"), ("CHARLIE", "Charlie")],
        )
    finally:
        con.close()


def _kite_provider(client: FakeKiteClient) -> KiteProvider:
    return KiteProvider(
        "recorded-test-key",
        "recorded-test-token",
        token_map={("ALPHA", "NSE"): 1, ("BRAVO", "NSE"): 2, ("CHARLIE", "NSE"): 3},
        client=client,
    )


def _use_provider(monkeypatch: pytest.MonkeyPatch, provider: KiteProvider) -> None:
    monkeypatch.setattr(fetch_daily, "get_provider", lambda name=None, *, con=None: provider)
    monkeypatch.setattr(provider._bucket, "acquire", lambda: None)


def _latest_ingestion(con: duckdb.DuckDBPyConnection, job: str) -> tuple[Any, ...]:
    row = con.execute(
        "SELECT status, rows_written, rows_rejected, error FROM ingestion_runs"
        " WHERE job = ? ORDER BY run_id DESC LIMIT 1",
        (job,),
    ).fetchone()
    assert row is not None
    return row


class TestKite429Storm:
    def test_exhausted_429_maps_to_provider_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        client = FakeKiteClient()
        client.failures[1] = [kite_exc.NetworkException("429 too many requests")] * 5
        provider = _kite_provider(client)
        monkeypatch.setattr(provider._bucket, "acquire", lambda: None)
        monkeypatch.setattr(time, "sleep", lambda *_: None)

        with pytest.raises(ProviderError, match="after 5 attempts") as caught:
            provider.history_daily("ALPHA", "NSE", DAY, DAY)
        assert isinstance(caught.value.__cause__, kite_exc.NetworkException)
        assert client.calls == [1] * 5

    def test_retry_budget_provider_error_and_partial_fetch(
        self, fetch_db: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = FakeKiteClient()
        client.failures[2] = [kite_exc.NetworkException("429 too many requests")] * 5
        provider = _kite_provider(client)
        _use_provider(monkeypatch, provider)
        monkeypatch.setattr(time, "sleep", lambda *_: None)

        assert fetch_daily.run(DAY, DAY, provider_name="kite") == 0
        assert client.calls.count(2) == 5  # configured tenacity budget, no sixth attempt

        con = get_connection()
        try:
            assert con.execute(
                "SELECT symbol, close FROM daily_ohlcv ORDER BY symbol"
            ).fetchall() == [("ALPHA", 101.0), ("CHARLIE", 103.0)]
            assert (
                con.execute("SELECT COUNT(*) FROM daily_ohlcv WHERE symbol = 'BRAVO'").fetchone()[0]
                == 0
            )
            assert con.execute("SELECT COUNT(*) FROM data_rejects").fetchone()[0] == 0
            # Deliberate P3/P8 policy: an isolated bad symbol cannot wedge the
            # universe; it is skipped, audited, and retried by an explicit run.
            assert get_checkpoint(con, JOB) == "CHARLIE"
            status, written, rejected, error = _latest_ingestion(con, JOB)
            assert (status, written, rejected) == ("partial", 2, 0)
            assert "BRAVO (ProviderError)" in error
        finally:
            con.close()


class TestKiteTokenExpiry:
    def test_auth_aborts_prefix_then_reauth_resumes(
        self, fetch_db: None, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        client = FakeKiteClient()
        client.failures[2] = [kite_exc.TokenException("expired")]
        provider = _kite_provider(client)
        _use_provider(monkeypatch, provider)

        with pytest.raises(KiteAuthRequired, match="re-authenticate"):
            fetch_daily.run(DAY, DAY, provider_name="kite")
        assert client.calls == [1, 2]  # CHARLIE was never requested

        con = get_connection()
        try:
            assert get_checkpoint(con, JOB) == "ALPHA"
            assert con.execute("SELECT symbol FROM daily_ohlcv ORDER BY symbol").fetchall() == [
                ("ALPHA",)
            ]
            assert _latest_ingestion(con, JOB)[0] == "failed"
        finally:
            con.close()

        # Re-authentication supplies a working client session. The second run
        # starts at BRAVO, not ALPHA; a further run is a no-op (idempotent).
        client.calls.clear()
        assert fetch_daily.run(DAY, DAY, provider_name="kite") == 0
        assert client.calls == [2, 3]
        assert fetch_daily.run(DAY, DAY, provider_name="kite") == 0
        assert client.calls == [2, 3]

        con = get_connection()
        try:
            assert con.execute("SELECT COUNT(*) FROM daily_ohlcv").fetchone()[0] == 3
            assert get_checkpoint(con, JOB) == "CHARLIE"
            assert _latest_ingestion(con, JOB) == ("success", 2, 0, None)
        finally:
            con.close()


@pytest.fixture()
def source_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    initialize_database()
    con = get_connection()
    yield con
    con.close()


def _single_ogd_config() -> dict[str, Any]:
    return {
        "base_url": "https://ogd.invalid",
        "resources": {
            "cpi_inflation": {
                "resource_id": "recorded-resource",
                "value_field": ["inflation_rate"],
                "period_field": ["month"],
                "period_format": "monthly",
            }
        },
    }


class TestMalformedMacroCsvJson:
    @pytest.mark.parametrize(
        ("payload", "error_fragment"),
        [
            ({"records": [{"shifted": "2026-01", "columns": "4.2"}]}, "no valid"),
            ({"records": []}, "no valid"),
            ("<html>gateway error</html>", "not JSON"),
        ],
    )
    def test_ogd_bad_payload_is_partial_without_fabricated_zeros(
        self,
        source_db: duckdb.DuckDBPyConnection,
        payload: Any,
        error_fragment: str,
    ) -> None:
        source = mospi.MospiSource(
            session=FakeSession([FakeResponse(payload)]),
            config=_single_ogd_config(),
            api_key="offline-key",
        )
        summary = mospi.sync(source_db, source=source)

        assert summary == {"synced": {}, "skipped": ["cpi_inflation"]}
        assert source_db.execute("SELECT COUNT(*) FROM macro_observations").fetchone()[0] == 0
        status, written, _, error = _latest_ingestion(source_db, mospi.JOB)
        assert (status, written) == ("partial", 0)
        assert error_fragment in error

    @pytest.mark.parametrize(
        "text",
        [
            "Date,BC_10YEAR\n09/02/2026",  # truncated record: no yield cell
            "BC_5YEAR,BC_10YEAR\n3.8,4.1",  # shifted layout: Date disappeared
        ],
    )
    def test_treasury_bad_csv_is_partial_without_default_values(
        self,
        source_db: duckdb.DuckDBPyConnection,
        monkeypatch: pytest.MonkeyPatch,
        text: str,
    ) -> None:
        monkeypatch.setattr(intl, "get_settings", lambda: types.SimpleNamespace(fred_api_key=""))
        source = intl.IntlSource(session=FakeSession([FakeResponse(text)]))
        summary = intl.sync(source_db, source=source, year=2026)

        assert summary["us_10y"] == 0
        assert "us_10y" in summary["skipped"]
        assert source_db.execute("SELECT COUNT(*) FROM benchmark_observations").fetchone()[0] == 0
        status, written, _, error = _latest_ingestion(source_db, intl.JOB)
        assert (status, written) == ("partial", 0)
        assert "us_10y" in error


class TestPartialJsonAndNetworkTruncation:
    def test_nse_json_decode_failure_skips_only_holidays(
        self, source_db: duckdb.DuckDBPyConnection
    ) -> None:
        responses = [
            FakeResponse("<html>cookies</html>"),
            FakeResponse('{"CM": [{"tradingDate":'),  # truncated JSON
            FakeResponse((FIXTURES / "nse_fiidii.json").read_text()),
        ]
        source = nse_open.NseOpenSource(session=FakeSession(responses))
        summary = nse_open.sync(source_db, source=source)

        assert summary["skipped"] == ["holidays"]
        assert summary["fii_dii"] == 3
        assert source_db.execute("SELECT COUNT(*) FROM benchmark_observations").fetchone()[0] == 4
        status, written, _, error = _latest_ingestion(source_db, nse_open.JOB)
        assert (status, written) == ("partial", 4)
        assert "holidays" in error and "not JSON" in error

    def test_intl_truncated_json_does_not_crash_sync_all(
        self,
        source_db: duckdb.DuckDBPyConnection,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            intl, "get_settings", lambda: types.SimpleNamespace(fred_api_key="offline-key")
        )
        source = intl.IntlSource(
            session=FakeSession(
                [
                    FakeResponse((FIXTURES / "treasury_yield_curve_new.csv").read_text()),
                    FakeResponse('{"observations": [{"date":'),  # truncated FRED JSON
                ]
            )
        )

        def intl_sync(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
            return intl.sync(con, source=source, year=2026)

        def clean_sync(con: duckdb.DuckDBPyConnection) -> dict[str, Any]:
            return {"skipped": []}

        monkeypatch.setattr(
            sync_all,
            "_load_sync",
            lambda path: intl_sync if path == "backend.sources.intl" else clean_sync,
        )
        monkeypatch.setattr(
            sync_all,
            "run_all",
            lambda con: {"checks_run": 0, "info": 0, "warn": 0, "fail": 0, "status": "green"},
        )
        results, _, hard_failure = sync_all.run(source_db)

        intl_result = next(row for row in results if row["source"] == "intl")
        assert intl_result["status"] == "partial"
        assert hard_failure is False  # sync_all therefore retains exit status 0
        assert (
            source_db.execute(
                "SELECT COUNT(*) FROM benchmark_observations WHERE series_key = 'us_10y'"
            ).fetchone()[0]
            == 2
        )
        assert (
            source_db.execute(
                "SELECT COUNT(*) FROM benchmark_observations WHERE series_key = 'us_fed_funds'"
            ).fetchone()[0]
            == 0
        )
        assert _latest_ingestion(source_db, intl.JOB)[0] == "partial"


class TestDuckDBLocked:
    def test_http_lock_uses_error_envelope_and_readiness_503(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
        monkeypatch.delenv("BAZZAR_API_TOKEN", raising=False)
        from backend import server

        def locked() -> duckdb.DuckDBPyConnection:
            raise duckdb.IOException("database is locked")

        monkeypatch.setattr(server, "get_connection", locked)
        client = TestClient(server.app, raise_server_exceptions=False)
        response = client.get("/api/v1/meta/ingestion")
        assert response.status_code == 500
        assert set(response.json()) == {"error"}
        assert response.json()["error"]["code"] == "internal_error"
        assert "traceback" not in response.text.lower()
        assert "database is locked" not in response.text

        ready = client.get("/api/v1/health/ready")
        assert ready.status_code == 503
        assert ready.json()["error"]["code"] == "service_unavailable"
        assert "not ready" in ready.json()["error"]["message"]

    def test_scheduler_records_lock_failure_and_survives(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
        initialize_database()

        def locked_auth(api_key: str = "") -> dict[str, Any]:
            raise duckdb.IOException("database is locked")

        monkeypatch.setattr(kite_auth, "auth_status", locked_auth)
        service = scheduler.SchedulerService()
        service.start(now=dt.datetime(2026, 10, 12, 12, tzinfo=scheduler.IST))
        try:
            service._acquire_and_run(
                "kite-auth-check",
                scheduled_for=dt.datetime(2026, 10, 12, 8, tzinfo=scheduler.IST),
                catchup=False,
            )
            deadline = time.monotonic() + 5
            rows: list[tuple[Any, ...]] = []
            while time.monotonic() < deadline:
                con = get_connection(read_only=True)
                try:
                    rows = con.execute(
                        "SELECT status, detail FROM scheduled_job_runs"
                        " WHERE job_id = 'kite-auth-check'"
                    ).fetchall()
                finally:
                    con.close()
                if rows:
                    break
                time.sleep(0.02)
            assert rows and rows[0][0] == "failed"
            assert "IOException: database is locked" in rows[0][1]
            assert service.started and service.scheduler.running
        finally:
            service.stop()
