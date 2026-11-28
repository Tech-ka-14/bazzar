"""Yearly parquet history export + external view (P8-A, roadmap 8.2).

Exports ``daily_ohlcv`` rows older than ``--retention-years`` (default 5)
into hive-partitioned parquet under
``<data dir>/parquet/daily_ohlcv/year=YYYY/*.parquet`` and (re)creates the
DuckDB view ``daily_ohlcv_history`` over them via
``read_parquet(..., hive_partitioning=true)``.

Hard rules:
  * The ``daily_ohlcv`` TABLE stays the authoritative store — this module
    NEVER deletes table rows. The export is a derived, regenerable copy plus
    a query convenience. A future retention phase (see docs/PERF.md) may
    prune old table rows only after export verification.
  * Idempotent: re-running rewrites each exported year partition in place
    (old rows in the table only grow; history is immutable market data).

CLI:
    python -m backend.history_export [--retention-years 5] [--no-view]
"""

from __future__ import annotations

import argparse
import datetime as dt
from pathlib import Path
from typing import Any

import duckdb

from .backup import _sql_string_literal
from .db import get_connection, get_data_dir
from .logging_config import get_logger

logger = get_logger("history_export")

HISTORY_VIEW = "daily_ohlcv_history"
DEFAULT_RETENTION_YEARS = 5


def parquet_root(data_dir: Path | None = None) -> Path:
    return (data_dir or get_data_dir()) / "parquet" / "daily_ohlcv"


def _cutoff(retention_years: int, today: dt.date | None = None) -> dt.date:
    """Rows strictly older than this many years are exported."""
    today = today or dt.date.today()
    try:
        return today.replace(year=today.year - retention_years)
    except ValueError:  # Feb 29 -> Feb 28
        return today.replace(year=today.year - retention_years, day=28)


def export_history(
    con: duckdb.DuckDBPyConnection,
    *,
    retention_years: int = DEFAULT_RETENTION_YEARS,
    create_view: bool = True,
    data_dir: Path | None = None,
    today: dt.date | None = None,
) -> dict[str, Any]:
    """Export old daily_ohlcv rows to yearly parquet; refresh the view.

    Returns a summary: per-year row counts and byte sizes, the cutoff date,
    and whether the external view was (re)created.
    """
    cutoff = _cutoff(retention_years, today)
    root = parquet_root(data_dir)
    root.mkdir(parents=True, exist_ok=True)

    years = [
        int(r[0])
        for r in con.execute(
            "SELECT DISTINCT year(date) FROM daily_ohlcv WHERE date < ? ORDER BY 1",
            (cutoff.isoformat(),),
        ).fetchall()
    ]

    exported: dict[str, dict[str, int]] = {}
    for year in years:
        year_dir = root / f"year={year}"
        year_dir.mkdir(parents=True, exist_ok=True)
        # Rewrite the partition in place: remove only files this module owns.
        for stale in year_dir.glob("*.parquet"):
            stale.unlink()
        target = year_dir / "data_0.parquet"
        count_row = con.execute(
            "SELECT COUNT(*) FROM daily_ohlcv WHERE date < ? AND year(date) = ?",
            (cutoff.isoformat(), year),
        ).fetchone()
        rows = int(count_row[0]) if count_row else 0
        con.execute(
            "COPY (SELECT symbol, exchange, date, open, high, low, close, volume"
            " FROM daily_ohlcv WHERE date < ? AND year(date) = ?"
            " ORDER BY symbol, exchange, date) TO ? (FORMAT PARQUET)",
            (cutoff.isoformat(), year, str(target)),
        )
        exported[str(year)] = {"rows": int(rows), "bytes": target.stat().st_size}
        logger.info("history partition exported", year=year, rows=rows, path=str(target))

    view_created = False
    con.execute("DROP VIEW IF EXISTS daily_ohlcv_history")
    if create_view and exported:
        # CREATE VIEW cannot take bind parameters (parser-level literal);
        # the glob is derived from our own data dir, not user input, and goes
        # through the audited _sql_string_literal escape hatch (P6 6.4).
        glob = str(root / "year=*" / "*.parquet")
        con.execute(
            f"CREATE VIEW daily_ohlcv_history AS"
            f" SELECT symbol, exchange, date, open, high, low, close, volume"
            f" FROM read_parquet({_sql_string_literal(glob)}, hive_partitioning = true)"
        )
        view_created = True
        logger.info("history view refreshed", view=HISTORY_VIEW, glob=glob)

    return {
        "cutoff": cutoff.isoformat(),
        "years": exported,
        "view": view_created,
        "root": str(root),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m backend.history_export",
        description="Export daily_ohlcv rows older than N years to yearly parquet "
        "partitions and refresh the daily_ohlcv_history view. The table is "
        "never modified (derived export only).",
    )
    parser.add_argument("--retention-years", type=int, default=DEFAULT_RETENTION_YEARS)
    parser.add_argument(
        "--no-view", dest="view", action="store_false", help="skip the external view refresh"
    )
    args = parser.parse_args(argv)

    con = get_connection()
    try:
        summary = export_history(con, retention_years=args.retention_years, create_view=args.view)
    finally:
        con.close()

    years_map: dict[str, dict[str, int]] = summary["years"]
    if not years_map:
        print(f"No daily_ohlcv rows older than {summary['cutoff']} — nothing to export.")
        return 0
    total_rows = sum(y["rows"] for y in years_map.values())
    total_bytes = sum(y["bytes"] for y in years_map.values())
    print(f"Exported daily_ohlcv history older than {summary['cutoff']} to {summary['root']}:")
    for year, stats in years_map.items():
        print(f"  year={year}: {stats['rows']} rows, {stats['bytes'] / 1e6:.2f} MB")
    print(
        f"Total: {total_rows} rows, {total_bytes / 1e6:.2f} MB"
        f" ({len(years_map)} year partitions);"
        f" view {HISTORY_VIEW} {'refreshed' if summary['view'] else 'not created'}."
    )
    print("Note: daily_ohlcv table rows were NOT removed — derived export only.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
