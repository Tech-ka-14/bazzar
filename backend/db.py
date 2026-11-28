"""DuckDB bootstrap for the Bazzar Terminal data layer.

`backend/db_config.json` is the single database setup configuration file:
every table, the full index universe, the macro indicator registry, the
benchmark series, and the fetch policy are defined there. The entire
database is created from — and only from — that file.

Usage:
    python3 -m backend.db          # create/seed the database and print a summary
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import duckdb

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
DEFAULT_CONFIG_PATH = PACKAGE_DIR / "db_config.json"


def load_config(path: str | None = None) -> dict[str, Any]:
    """Load the database setup configuration (defaults to backend/db_config.json)."""
    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with open(config_path, encoding="utf-8") as fh:
        return json.load(fh)


def get_data_dir() -> Path:
    """Data directory holding bazzar.duckdb and the chart cache.

    Overridable with the BAZZAR_DATA_DIR environment variable; defaults to
    ./data relative to the repo root (per db_config.json -> database.path).
    """
    env = os.environ.get("BAZZAR_DATA_DIR")
    if env:
        return Path(env).expanduser().resolve()
    db_rel = Path(load_config()["database"]["path"])  # e.g. data/bazzar.duckdb
    return (REPO_ROOT / db_rel).parent


def get_db_path() -> Path:
    config = load_config()
    return get_data_dir() / Path(config["database"]["path"]).name


def duckdb_threads() -> int:
    """Worker threads configured on every new DuckDB connection (P8-A).

    Bounded default ``min(4, cpu_count)``: the API server uses a
    connection-per-request pattern, so letting every connection spawn
    cpu_count workers oversubscribes the host under concurrent requests.
    Measured neutral-to-positive on the P8-A benchmark (docs/PERF.md).
    Override with the ``BAZZAR_DUCKDB_THREADS`` environment variable.
    """
    env = os.environ.get("BAZZAR_DUCKDB_THREADS")
    if env:
        try:
            return max(1, int(env))
        except ValueError:
            pass  # fall through to the bounded default
    return max(1, min(4, os.cpu_count() or 1))


def get_connection(read_only: bool = False) -> duckdb.DuckDBPyConnection:
    """Open a DuckDB connection to the configured database file."""
    db_path = get_db_path()
    if not read_only:
        db_path.parent.mkdir(parents=True, exist_ok=True)
    return duckdb.connect(
        str(db_path), read_only=read_only, config={"threads": str(duckdb_threads())}
    )


def _create_table_sql(name: str, spec: dict[str, Any]) -> str:
    cols = ", ".join(f"{c['name']} {c['type']}" for c in spec["columns"])
    pk = spec.get("primary_key")
    if pk:
        cols += f", PRIMARY KEY ({', '.join(pk)})"
    return f"CREATE TABLE IF NOT EXISTS {name} ({cols})"


def _seed_index_master(con: duckdb.DuckDBPyConnection, config: dict[str, Any]) -> int:
    indices = sorted(config["indices"], key=lambda d: d["sort_order"])
    con.execute("DELETE FROM index_master")
    con.executemany(
        "INSERT INTO index_master (symbol, name, exchange, category, active, sort_order)"
        " VALUES (?, ?, ?, ?, TRUE, ?)",
        [(d["symbol"], d["name"], d["exchange"], d["category"], d["sort_order"]) for d in indices],
    )
    return len(indices)


def _seed_macro_series(con: duckdb.DuckDBPyConnection, config: dict[str, Any]) -> int:
    entries = config["macro_indicators"]
    con.execute("DELETE FROM macro_series")
    con.executemany(
        "INSERT INTO macro_series (key, title, category, unit, frequency, source, source_url)"
        " VALUES (?, ?, ?, ?, ?, ?, ?)",
        [
            (
                m["key"],
                m["title"],
                m["category"],
                m["unit"],
                m["frequency"],
                m["source"],
                m["source_url"],
            )
            for m in entries
        ],
    )
    return len(entries)


def _seed_benchmark_series(con: duckdb.DuckDBPyConnection, config: dict[str, Any]) -> int:
    con.execute("DELETE FROM benchmark_series")
    count = 0
    for group in config["benchmarks"]:
        for series in group["series"]:
            con.execute(
                "INSERT INTO benchmark_series (key, name, unit) VALUES (?, ?, ?)",
                (series["key"], series["name"], group["unit"]),
            )
            count += 1
    return count


def initialize_database(config_path: str | None = None) -> dict[str, int]:
    """Migrate to the latest schema, then seed config-derived reference data.

    Flow (P2):
      1. ``migrate_to_latest`` applies pending SQL migrations (baseline +
         ops tables: data_rejects, ingestion_runs, trading_calendar).
      2. Config safety net: CREATE TABLE IF NOT EXISTS for any table present
         in db_config.json but not yet covered by a migration.
      3. Seeds: index_master, macro_series, benchmark_series are rebuilt from
         db_config.json; trading_calendar is upserted from the NSE seed CSV.

    Idempotent: safe to run on every startup.
    """
    from .calendar import seed_trading_calendar  # local import: avoid cycle
    from .migrate import migrate_to_latest  # local import: migrate imports db

    config = load_config(config_path)
    con = get_connection()
    try:
        applied = migrate_to_latest(con)
        for name, spec in config["tables"].items():
            con.execute(_create_table_sql(name, spec))
        summary = {
            "tables": len(config["tables"]),
            "migrations_applied": len(applied),
            "index_master": _seed_index_master(con, config),
            "macro_series": _seed_macro_series(con, config),
            "benchmark_series": _seed_benchmark_series(con, config),
            "trading_calendar": seed_trading_calendar(con),
        }
    finally:
        con.close()
    return summary


def main() -> None:
    summary = initialize_database()
    db_path = get_db_path()
    print(f"Initialized Bazzar database at {db_path}")
    print(f"  tables created : {summary['tables']}")
    print(f"  migrations applied: {summary['migrations_applied']}")
    print(f"  index_master   : {summary['index_master']} indices seeded")
    print(f"  macro_series   : {summary['macro_series']} indicators seeded")
    print(f"  benchmark_series: {summary['benchmark_series']} series seeded")
    print(f"  trading_calendar: {summary['trading_calendar']} calendar days seeded")


if __name__ == "__main__":
    main()
