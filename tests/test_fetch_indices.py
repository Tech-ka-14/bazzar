"""Index fetch orchestration: checkpoints, validation, audit and CLI failures."""

from __future__ import annotations

from pathlib import Path

import pytest

from backend import fetch_indices
from backend.db import get_connection, initialize_database
from backend.fetch_indices import JOB
from backend.providers.base import ProviderAuthRequired, ProviderError
from backend.providers.openalgo import CredentialsNotConfigured

DAY = "2025-01-06"


class FakeProvider:
    name = "fake"

    def __init__(self, failures: dict[str, Exception] | None = None) -> None:
        self.failures = failures or {}
        self.calls: list[str] = []

    def history_daily(self, symbol: str, exchange: str, start: str, end: str) -> list[dict]:
        self.calls.append(symbol)
        if symbol in self.failures:
            raise self.failures[symbol]
        return [
            {
                "date": DAY,
                "open": 100.0,
                "high": 110.0,
                "low": 90.0,
                "close": 105.0,
            }
        ]


@pytest.fixture()
def index_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[str]:
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    initialize_database()
    con = get_connection()
    try:
        con.execute("UPDATE index_master SET active = FALSE")
        symbols = [
            row[0]
            for row in con.execute(
                "SELECT symbol FROM index_master ORDER BY sort_order LIMIT 3"
            ).fetchall()
        ]
        con.executemany(
            "UPDATE index_master SET active = TRUE WHERE symbol = ?",
            [(symbol,) for symbol in symbols],
        )
    finally:
        con.close()
    return symbols


def _install(monkeypatch: pytest.MonkeyPatch, provider: FakeProvider) -> None:
    # The fixture already initialized the schema; avoid re-seeding index_master
    # (which intentionally reactivates the full configured universe).
    monkeypatch.setattr(fetch_indices, "initialize_database", lambda: None)
    monkeypatch.setattr(fetch_indices, "get_provider", lambda name=None, *, con=None: provider)


def test_fetch_indices_writes_snapshot_and_checkpoint_resume(
    index_db: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider()
    _install(monkeypatch, provider)
    assert fetch_indices.run(DAY, DAY) == 0
    assert provider.calls == index_db

    con = get_connection()
    try:
        assert con.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0] == 3
        assert (
            con.execute(
                "SELECT COUNT(*) FROM index_snapshot WHERE close = 105 AND as_of = ?",
                (DAY,),
            ).fetchone()[0]
            == 3
        )
        assert con.execute(
            "SELECT status, rows_written FROM ingestion_runs WHERE job = ?", (JOB,)
        ).fetchone() == ("success", 3)
    finally:
        con.close()

    assert fetch_indices.run(DAY, DAY) == 0
    assert provider.calls == index_db  # completed checkpoint: no provider calls


def test_fetch_indices_single_failure_skips_advances_and_marks_partial(
    index_db: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider({index_db[0]: ProviderError("bad response")})
    _install(monkeypatch, provider)
    assert fetch_indices.run(DAY, DAY) == 0

    con = get_connection()
    try:
        assert con.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0] == 2
        assert (
            con.execute(
                "SELECT last_symbol FROM fetch_checkpoint WHERE job = ?", (JOB,)
            ).fetchone()[0]
            == index_db[-1]
        )
        status, error = con.execute(
            "SELECT status, error FROM ingestion_runs WHERE job = ?", (JOB,)
        ).fetchone()
        assert status == "partial"
        assert f"{index_db[0]} (ProviderError)" in error
    finally:
        con.close()


def test_fetch_indices_auth_aborts_at_last_good_prefix(
    index_db: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    provider = FakeProvider({index_db[1]: ProviderAuthRequired("expired")})
    _install(monkeypatch, provider)
    with pytest.raises(ProviderAuthRequired):
        fetch_indices.run(DAY, DAY)
    assert provider.calls == index_db[:2]

    con = get_connection()
    try:
        assert con.execute("SELECT COUNT(*) FROM index_daily").fetchone()[0] == 1
        assert (
            con.execute(
                "SELECT last_symbol FROM fetch_checkpoint WHERE job = ?", (JOB,)
            ).fetchone()[0]
            == index_db[0]
        )
        assert (
            con.execute("SELECT status FROM ingestion_runs WHERE job = ?", (JOB,)).fetchone()[0]
            == "failed"
        )
    finally:
        con.close()


def test_fetch_indices_cli_maps_expected_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    args = fetch_indices.build_parser().parse_args(["--provider", "kite"])
    assert args.provider == "kite"

    for error, expected in (
        (CredentialsNotConfigured("missing"), 2),
        (ProviderAuthRequired("expired"), 3),
        (ProviderError("failed"), 2),
    ):
        monkeypatch.setattr(
            fetch_indices, "run", lambda *a, _error=error, **k: (_ for _ in ()).throw(_error)
        )
        assert fetch_indices.main([]) == expected
