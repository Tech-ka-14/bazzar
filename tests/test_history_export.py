"""P8-A (roadmap 8.2): yearly parquet history export + external view.

Rules under test:
  * only rows older than the retention window are exported, partitioned by year;
  * the daily_ohlcv TABLE is never modified (derived export, no deletion);
  * the daily_ohlcv_history view reads back exactly the exported rows;
  * the export is idempotent (re-run rewrites partitions, same result);
  * nothing-to-export is a clean no-op.
"""

from __future__ import annotations

import datetime as dt

import pytest

from backend.db import get_connection, initialize_database
from backend.history_export import HISTORY_VIEW, export_history, main, parquet_root


def _bar(day: str, close: float = 100.0):
    return {"date": day, "open": close, "high": close, "low": close, "close": close, "volume": 1}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    initialize_database()
    con = get_connection()
    # Old rows (exportable) + recent rows (must stay table-only).
    con.executemany(
        "INSERT INTO daily_ohlcv (symbol, exchange, date, open, high, low, close, volume)"
        " VALUES (?, 'NSE', ?, ?, ?, ?, ?, ?)",
        [
            ("AAA", "2018-06-01", 10.0, 11.0, 9.0, 10.5, 100),
            ("AAA", "2019-06-03", 20.0, 21.0, 19.0, 20.5, 200),
            ("BBB", "2019-06-03", 30.0, 31.0, 29.0, 30.5, 300),
            ("AAA", "2026-10-09", 40.0, 41.0, 39.0, 40.5, 400),  # recent
        ],
    )
    yield con, tmp_path
    con.close()


def _table_rows(con):
    return con.execute("SELECT COUNT(*) FROM daily_ohlcv").fetchone()[0]


def test_export_partitions_by_year_and_keeps_table(db):
    con, tmp_path = db
    today = dt.date(2026, 10, 12)
    before = _table_rows(con)

    summary = export_history(con, retention_years=5, today=today)

    assert summary["cutoff"] == "2021-10-12"
    assert summary["view"] is True
    years = summary["years"]
    assert set(years) == {"2018", "2019"}
    assert years["2018"]["rows"] == 1
    assert years["2019"]["rows"] == 2

    root = parquet_root(tmp_path)
    assert (root / "year=2018" / "data_0.parquet").exists()
    assert (root / "year=2019" / "data_0.parquet").exists()
    assert not (root / "year=2026").exists()

    # The table is authoritative and untouched.
    assert _table_rows(con) == before

    # The external view reads back exactly the exported (old) rows.
    view_rows = con.execute(
        f"SELECT symbol, date::VARCHAR, close FROM {HISTORY_VIEW} ORDER BY symbol, date"
    ).fetchall()
    assert view_rows == [
        ("AAA", "2018-06-01", 10.5),
        ("AAA", "2019-06-03", 20.5),
        ("BBB", "2019-06-03", 30.5),
    ]


def test_export_is_idempotent(db):
    con, tmp_path = db
    today = dt.date(2026, 10, 12)
    first = export_history(con, retention_years=5, today=today)
    second = export_history(con, retention_years=5, today=today)
    assert first["years"] == second["years"]
    root = parquet_root(tmp_path)
    for year_dir in root.glob("year=*"):
        assert len(list(year_dir.glob("*.parquet"))) == 1  # rewritten, not duplicated
    assert _table_rows(con) == 4


def test_export_without_view(db):
    con, _ = db
    summary = export_history(con, retention_years=5, today=dt.date(2026, 10, 12), create_view=False)
    assert summary["view"] is False
    assert set(summary["years"]) == {"2018", "2019"}  # export still happened
    exists = con.execute(
        "SELECT COUNT(*) FROM information_schema.views WHERE table_name = ?",
        (HISTORY_VIEW,),
    ).fetchone()[0]
    assert exists == 0  # no view created
    assert _table_rows(con) == 4


def test_nothing_to_export_is_clean_noop(db):
    con, _ = db
    con.execute("DELETE FROM daily_ohlcv")
    summary = export_history(con, retention_years=5, today=dt.date(2026, 10, 12))
    assert summary["years"] == {}
    assert summary["view"] is False
    assert main(["--retention-years", "5"]) == 0  # CLI handles the empty case


def test_cli_exports(db, capsys):
    con, _ = db
    rc = main(["--retention-years", "5"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "year=2018" in out
    assert "NOT removed" in out
    assert _table_rows(con) == 4
