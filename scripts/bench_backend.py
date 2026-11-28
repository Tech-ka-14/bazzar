#!/usr/bin/env python3
"""P8-A (roadmap 8.1): backend performance benchmarks — measure-first.

Seeds a synthetic DuckDB (deterministic, no network, no real market data)
with ~500 symbols x 1500 days of ``daily_ohlcv``, then measures:

  a) single-symbol range query     — the stock chart/bars read shape
  b) latest-per-symbol full scan   — the indices/home quote read shape
  c) validated upsert throughput   — rows/sec through the REAL write path
     (``backend.validation.upsert_daily_ohlcv``, validation + quarantine +
     idempotent ON CONFLICT upsert, exactly what fetch_daily runs)
  d) parquet export                — full-table COPY TO parquet: time + size

Timing lives in this script, NOT in the pytest suite. Run before and after
any tuning and record both runs in docs/PERF.md.

Usage:
    python scripts/bench_backend.py [--label before] [--json-out bench.json]
                                    [--symbols 500] [--days 1500] [--repeats 5]
                                    [--data-dir DIR] [--keep]

The benchmark sets BAZZAR_DATA_DIR to an isolated temp directory (default
``<system temp>/bazzar-bench``) so it never touches a real database. Set
BAZZAR_DUCKDB_THREADS to compare thread configurations (read by
``backend.db.get_connection`` once P8-A lands; printed either way).
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

# Deterministic synthetic-data window: entirely before the seeded trading
# calendar coverage (2025+), so validation's calendar check is a no-op and
# results are reproducible regardless of the calendar CSV.
SEED_START = dt.date(2018, 1, 2)
UPSERT_START = dt.date(2022, 3, 1)  # disjoint from the seeded window


def _iso(d: dt.date) -> str:
    return d.isoformat()


def seed_database(con, symbols: int, days: int) -> int:
    """Bulk-seed daily_ohlcv via deterministic SQL (hash-derived prices).

    This bypasses the validated write path on purpose: seeding is test
    fixture setup, not ingestion. Prices are pure functions of
    (symbol, day-index), so every run produces byte-identical data.
    """
    con.execute(
        """
        INSERT INTO daily_ohlcv
        SELECT 'SYM' || lpad(s::VARCHAR, 4, '0') AS symbol,
               'NSE' AS exchange,
               (DATE '2018-01-02' + (d * INTERVAL 1 DAY))::DATE AS date,
               round(50 + (hash(symbol) % 900) + (((hash(symbol, d) % 200)::BIGINT) - 100) / 10.0, 2) AS open,
               round(52 + (hash(symbol) % 900) + (((hash(symbol, d) % 200)::BIGINT) - 100) / 10.0, 2) AS high,
               round(48 + (hash(symbol) % 900) + (((hash(symbol, d) % 200)::BIGINT) - 100) / 10.0, 2) AS low,
               round(50 + (hash(symbol) % 900) + (((hash(symbol, d) % 200)::BIGINT) - 100) / 10.0, 2) AS close,
               (hash(symbol, d, 'v') % 1000000)::BIGINT AS volume
        FROM range(0, ?) t1(s), range(0, ?) t2(d)
        """,
        (symbols, days),
    )
    return con.execute("SELECT COUNT(*) FROM daily_ohlcv").fetchone()[0]


def gen_bars(symbol: str, start: dt.date, days: int) -> list[dict]:
    """Deterministic valid OHLCV bars for the upsert-throughput bench."""
    bars = []
    seed = sum(ord(c) for c in symbol)
    for i in range(days):
        day = start + dt.timedelta(days=i)
        px = 100.0 + ((seed * 31 + i * 7) % 500) / 10.0
        bars.append(
            {
                "date": _iso(day),
                "open": round(px, 2),
                "high": round(px + 1.0, 2),
                "low": round(px - 1.0, 2),
                "close": round(px + 0.25, 2),
                "volume": 1000 + (seed * 13 + i) % 5000,
            }
        )
    return bars


def _time(fn, repeats: int) -> dict[str, float]:
    samples = []
    for _ in range(repeats):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return {"min_ms": min(samples), "median_ms": statistics.median(samples), "n": repeats}


def run_benchmarks(
    data_dir: Path, symbols: int, days: int, upsert_symbols: int, upsert_days: int, repeats: int
) -> dict:
    os.environ["BAZZAR_DATA_DIR"] = str(data_dir)
    from backend.db import get_connection, initialize_database
    from backend.validation import upsert_daily_ohlcv

    initialize_database()
    con = get_connection()
    results: dict = {"config": {}}
    try:
        threads = con.execute("SELECT current_setting('threads')").fetchone()[0]
        results["config"] = {
            "symbols": symbols,
            "days": days,
            "duckdb_threads": threads,
            "env_threads": os.environ.get("BAZZAR_DUCKDB_THREADS"),
            "cpu_count": os.cpu_count(),
        }
        import duckdb

        results["config"]["duckdb_version"] = duckdb.__version__

        t0 = time.perf_counter()
        seeded = seed_database(con, symbols, days)
        results["seed"] = {
            "rows": seeded,
            "seconds": round(time.perf_counter() - t0, 3),
        }

        # (a) single-symbol range query — stock bars endpoint shape
        range_start = _iso(SEED_START + dt.timedelta(days=365))
        range_end = _iso(SEED_START + dt.timedelta(days=365 + 250))

        def q_single():
            return con.execute(
                "SELECT date, open, high, low, close, volume FROM daily_ohlcv"
                " WHERE symbol = ? AND exchange = 'NSE' AND date BETWEEN ? AND ?"
                " ORDER BY date",
                ("SYM0123", range_start, range_end),
            ).fetchall()

        results["single_symbol_range"] = _time(q_single, repeats)
        results["single_symbol_range"]["rows"] = len(q_single())

        # (b) latest-per-symbol full scan — indices/home quote shape
        def q_latest():
            return con.execute(
                "SELECT symbol, date, close FROM ("
                " SELECT symbol, date, close,"
                " row_number() OVER (PARTITION BY symbol ORDER BY date DESC) AS rn"
                " FROM daily_ohlcv"
                ") WHERE rn = 1"
            ).fetchall()

        results["latest_per_symbol_scan"] = _time(q_latest, repeats)
        results["latest_per_symbol_scan"]["rows"] = len(q_latest())

        # (c) validated upsert throughput through the REAL write path
        bench_symbols = [f"BENCH{i:04d}" for i in range(upsert_symbols)]
        t0 = time.perf_counter()
        written = rejected = 0
        for sym in bench_symbols:
            w, r = upsert_daily_ohlcv(
                con,
                job="bench",
                symbol=sym,
                exchange="NSE",
                bars=gen_bars(sym, UPSERT_START, upsert_days),
            )
            written += w
            rejected += r
        insert_s = time.perf_counter() - t0
        results["upsert_insert"] = {
            "rows": written,
            "rejected": rejected,
            "seconds": round(insert_s, 3),
            "rows_per_sec": round(written / insert_s, 1) if insert_s else None,
        }
        # second pass over the same rows: idempotent ON CONFLICT update path
        t0 = time.perf_counter()
        rewritten = 0
        for sym in bench_symbols:
            w, _ = upsert_daily_ohlcv(
                con,
                job="bench",
                symbol=sym,
                exchange="NSE",
                bars=gen_bars(sym, UPSERT_START, upsert_days),
            )
            rewritten += w
        update_s = time.perf_counter() - t0
        results["upsert_update"] = {
            "rows": rewritten,
            "seconds": round(update_s, 3),
            "rows_per_sec": round(rewritten / update_s, 1) if update_s else None,
        }

        # (d) parquet export of the full table: time + size
        export_dir = data_dir / "bench_parquet"
        export_dir.mkdir(parents=True, exist_ok=True)
        target = export_dir / "daily_ohlcv_full.parquet"
        if target.exists():
            target.unlink()
        total_rows = con.execute("SELECT COUNT(*) FROM daily_ohlcv").fetchone()[0]
        t0 = time.perf_counter()
        con.execute(
            "COPY (SELECT * FROM daily_ohlcv) TO ? (FORMAT PARQUET)",
            (str(target),),
        )
        export_s = time.perf_counter() - t0
        results["parquet_export"] = {
            "rows": total_rows,
            "seconds": round(export_s, 3),
            "size_mb": round(target.stat().st_size / 1e6, 2),
            "rows_per_sec": round(total_rows / export_s, 1) if export_s else None,
        }
        results["db_file_mb"] = round((data_dir / "bazzar.duckdb").stat().st_size / 1e6, 2)
    finally:
        con.close()
    return results


def _fmt_ms(m: dict) -> str:
    return f"{m['median_ms']:.1f} ms (min {m['min_ms']:.1f}, n={m['n']})"


def print_table(results: dict, label: str) -> None:
    c = results["config"]
    print(f"\n=== Bazzar backend benchmark [{label}] ===")
    print(
        f"duckdb {c['duckdb_version']}, threads={c['duckdb_threads']} "
        f"(env BAZZAR_DUCKDB_THREADS={c['env_threads']}, cpu_count={c['cpu_count']}), "
        f"seed={c['symbols']} symbols x {c['days']} days "
        f"({results['seed']['rows']} rows in {results['seed']['seconds']}s)"
    )
    print(f"  db file size: {results['db_file_mb']} MB")
    print(f"  a) single-symbol range query : {_fmt_ms(results['single_symbol_range'])}")
    print(f"  b) latest-per-symbol scan    : {_fmt_ms(results['latest_per_symbol_scan'])}")
    u = results["upsert_insert"]
    print(
        f"  c) validated upsert (insert) : {u['rows']} rows in {u['seconds']}s "
        f"-> {u['rows_per_sec']} rows/s ({u['seconds'] / (c['symbols'] or 1):.4f}s/symbol)"
    )
    u2 = results["upsert_update"]
    print(
        f"  c') idempotent re-upsert     : {u2['rows']} rows in {u2['seconds']}s "
        f"-> {u2['rows_per_sec']} rows/s"
    )
    p = results["parquet_export"]
    print(
        f"  d) parquet export            : {p['rows']} rows in {p['seconds']}s "
        f"-> {p['size_mb']} MB ({p['rows_per_sec']} rows/s)"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--label", default="run")
    parser.add_argument("--json-out", default=None, help="append results to this JSON file")
    parser.add_argument("--symbols", type=int, default=500)
    parser.add_argument("--days", type=int, default=1500)
    parser.add_argument("--upsert-symbols", type=int, default=100)
    parser.add_argument("--upsert-days", type=int, default=365)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument(
        "--data-dir",
        default=os.path.join(tempfile.gettempdir(), "bazzar-bench"),
        help="isolated BAZZAR_DATA_DIR for the benchmark (default: temp dir)",
    )
    parser.add_argument("--keep", action="store_true", help="reuse existing seeded db")
    args = parser.parse_args(argv)

    data_dir = Path(args.data_dir)
    db_file = data_dir / "bazzar.duckdb"
    if db_file.exists() and not args.keep:
        import shutil

        shutil.rmtree(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    fresh = not db_file.exists()

    if fresh:
        results = run_benchmarks(
            data_dir, args.symbols, args.days, args.upsert_symbols, args.upsert_days, args.repeats
        )
    else:
        print(f"reusing seeded db at {db_file}")
        results = run_benchmarks(
            data_dir, args.symbols, 0, args.upsert_symbols, args.upsert_days, args.repeats
        )
    print_table(results, args.label)

    if args.json_out:
        out_path = Path(args.json_out)
        history = json.loads(out_path.read_text()) if out_path.exists() else []
        history.append(
            {"label": args.label, "timestamp": dt.datetime.now(dt.UTC).isoformat(), **results}
        )
        out_path.write_text(json.dumps(history, indent=2))
        print(f"  results appended to {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
