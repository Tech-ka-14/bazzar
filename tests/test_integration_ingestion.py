"""P10-B integration: recorded responses through the real ingestion pipeline.

These are intentionally not another set of parser unit tests. Real provider
normalisation feeds ``fetch_daily`` -> validation -> DuckDB upsert -> checkpoint.
HTTP is replaced only at the session/SDK boundary with sanitized local fixtures.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import zipfile
from pathlib import Path
from typing import Any

import pytest

from backend import fetch_daily
from backend.db import get_connection, initialize_database
from backend.fetch_daily import JOB, get_checkpoint
from backend.providers.kite import KiteProvider
from backend.providers.nse_bhavcopy import NseBhavcopyProvider

FIXTURES = Path(__file__).parent / "fixtures"
START = "2025-01-06"
END = "2025-01-07"


class RecordedKite:
    def __init__(self) -> None:
        self.payload = json.loads((FIXTURES / "kite_history_infy.json").read_text())
        self.calls: list[dict[str, Any]] = []

    def historical_data(
        self, token: int, start: dt.date, end: dt.date, **kwargs: Any
    ) -> list[dict[str, Any]]:
        self.calls.append({"token": token, "start": start, "end": end, **kwargs})
        return list(self.payload)


class RecordedNseSession:
    def __init__(self, csv_text: str) -> None:
        self.headers: dict[str, str] = {}
        self.csv_text = csv_text
        self.calls: list[str] = []

    def get(self, url: str, timeout: int) -> RecordedNseResponse:
        self.calls.append(url)
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr("BhavCopy_NSE_CM_20250106.csv", self.csv_text)
        return RecordedNseResponse(buffer.getvalue())


class RecordedNseResponse:
    status_code = 200

    def __init__(self, content: bytes) -> None:
        self.content = content

    def raise_for_status(self) -> None:
        return None


def _seed_securities(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, symbols: list[str]) -> None:
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    initialize_database()
    con = get_connection()
    try:
        con.executemany(
            "INSERT INTO securities (symbol, name, exchange, instrument_type, isin, active)"
            " VALUES (?, ?, 'NSE', 'EQ', NULL, TRUE)",
            [(symbol, symbol) for symbol in symbols],
        )
    finally:
        con.close()


def _install_provider(monkeypatch: pytest.MonkeyPatch, provider: Any) -> None:
    monkeypatch.setattr(fetch_daily, "get_provider", lambda name=None, *, con=None: provider)
    monkeypatch.setattr(provider._bucket, "acquire", lambda: None)


def test_recorded_kite_parse_validate_upsert_checkpoint_and_idempotent_replay(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_securities(monkeypatch, tmp_path, ["INFY"])
    client = RecordedKite()
    provider = KiteProvider(
        "integration-key",
        "integration-token",
        token_map={("INFY", "NSE"): 408065},
        client=client,
    )
    _install_provider(monkeypatch, provider)

    assert fetch_daily.run(START, END, provider_name="kite") == 0
    assert client.calls == [
        {
            "token": 408065,
            "start": dt.date(2025, 1, 6),
            "end": dt.date(2025, 1, 7),
            "interval": "day",
            "continuous": False,
            "oi": False,
        }
    ]

    con = get_connection()
    try:
        rows = con.execute(
            "SELECT symbol, exchange, date, open, high, low, close, volume"
            " FROM daily_ohlcv ORDER BY date"
        ).fetchall()
        assert [(r[0], r[1], str(r[2]), *r[3:]) for r in rows] == [
            ("INFY", "NSE", "2025-01-06", 1500.0, 1520.0, 1490.0, 1510.0, 123456),
            ("INFY", "NSE", "2025-01-07", 1512.0, 1530.0, 1505.0, 1524.5, 124000),
        ]
        columns = con.execute(
            "SELECT column_name, data_type FROM information_schema.columns"
            " WHERE table_name = 'daily_ohlcv' ORDER BY ordinal_position"
        ).fetchall()
        assert columns == [
            ("symbol", "VARCHAR"),
            ("exchange", "VARCHAR"),
            ("date", "DATE"),
            ("open", "DOUBLE"),
            ("high", "DOUBLE"),
            ("low", "DOUBLE"),
            ("close", "DOUBLE"),
            ("volume", "BIGINT"),
        ]
        assert get_checkpoint(con, JOB) == "INFY"
        assert con.execute(
            "SELECT status, rows_written, rows_rejected FROM ingestion_runs WHERE job = ?",
            (JOB,),
        ).fetchone() == ("success", 2, 0)

        # Normal checkpoint resume does not even issue another provider call.
        assert fetch_daily.run(START, END, provider_name="kite") == 0
        assert len(client.calls) == 1

        # An explicit replay of the same recorded range exercises ON CONFLICT
        # re-upsert: provider/audit work repeats, but the table gains zero rows.
        con.execute("DELETE FROM fetch_checkpoint WHERE job = ?", (JOB,))
    finally:
        con.close()

    assert fetch_daily.run(START, END, provider_name="kite") == 0
    assert len(client.calls) == 2
    con = get_connection()
    try:
        assert con.execute("SELECT COUNT(*) FROM daily_ohlcv").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM data_rejects").fetchone()[0] == 0
    finally:
        con.close()


def test_recorded_nse_bhavcopy_corrupt_row_is_quarantined_end_to_end(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _seed_securities(monkeypatch, tmp_path, ["INFY", "TCS"])
    session = RecordedNseSession((FIXTURES / "nse_bhavcopy_20250106.csv").read_text())
    provider = NseBhavcopyProvider(session=session)
    _install_provider(monkeypatch, provider)

    assert fetch_daily.run(START, START, provider_name="nse_bhavcopy") == 0
    assert len(session.calls) == 2  # one real archive parse per requested symbol

    con = get_connection()
    try:
        assert con.execute(
            "SELECT symbol, close, volume FROM daily_ohlcv ORDER BY symbol"
        ).fetchall() == [("TCS", 4040.0, 999)]
        assert (
            con.execute("SELECT COUNT(*) FROM daily_ohlcv WHERE symbol = 'INFY'").fetchone()[0] == 0
        )  # no zero-filled substitute for the corrupt row
        reject = con.execute("SELECT job, table_name, payload, reason FROM data_rejects").fetchone()
        assert reject is not None
        assert reject[:2] == (JOB, "daily_ohlcv")
        assert json.loads(reject[2])["symbol"] == "INFY"
        assert "high (90.0) < low (95.0)" in reject[3]
        assert get_checkpoint(con, JOB) == "TCS"
        assert con.execute(
            "SELECT status, rows_written, rows_rejected FROM ingestion_runs WHERE job = ?",
            (JOB,),
        ).fetchone() == ("success", 1, 1)
    finally:
        con.close()

    assert fetch_daily.run(START, START, provider_name="nse_bhavcopy") == 0
    assert len(session.calls) == 2
    con = get_connection(read_only=True)
    try:
        assert con.execute("SELECT COUNT(*) FROM daily_ohlcv").fetchone()[0] == 1
    finally:
        con.close()
