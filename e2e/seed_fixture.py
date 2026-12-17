"""Create the deterministic, offline DuckDB fixture used by Playwright.

The normal database bootstrap owns schema/migrations and reference data.  This
module adds only the observations needed by the terminal journey; it never
contacts Kite or any other market-data provider.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import os

from backend import analytics
from backend.db import get_connection, get_db_path, initialize_database, load_config

END = dt.date(2025, 2, 4)
DAYS = 420


def _dates(count: int) -> list[dt.date]:
    start = END - dt.timedelta(days=count - 1)
    return [start + dt.timedelta(days=offset) for offset in range(count)]


def seed() -> dict[str, int | str]:
    if os.environ.get("BAZZAR_E2E_FIXTURE") != "1" or not os.environ.get("BAZZAR_DATA_DIR"):
        raise RuntimeError(
            "Refusing to seed without BAZZAR_E2E_FIXTURE=1 and an isolated BAZZAR_DATA_DIR"
        )

    initialize_database()
    config = load_config()
    with get_connection() as con:
        con.execute("DELETE FROM daily_ohlcv")
        con.execute("DELETE FROM index_daily")
        con.execute("DELETE FROM benchmark_observations")
        con.execute("DELETE FROM macro_observations")

        con.execute("DELETE FROM securities WHERE symbol = 'INFY' AND exchange = 'NSE'")
        con.execute(
            "INSERT INTO securities "
            "(symbol, name, exchange, instrument_type, active) "
            "VALUES ('INFY', 'Infosys (E2E fixture)', 'NSE', 'EQ', TRUE)"
        )

        closes = [
            1000.0 + 0.8 * offset + 35.0 * math.sin(offset / 9.0) + 12.0 * math.cos(offset / 17.0)
            for offset in range(DAYS)
        ]
        equity_rows = []
        for offset, (day, close) in enumerate(zip(_dates(DAYS), closes, strict=True)):
            open_price = closes[offset - 1] if offset else close - 2.0
            equity_rows.append(
                (
                    "INFY",
                    "NSE",
                    day,
                    open_price,
                    max(open_price, close) + 8.0,
                    min(open_price, close) - 8.0,
                    close,
                    1_000_000 + offset * 1_000,
                )
            )
        con.executemany(
            "INSERT INTO daily_ohlcv "
            "(symbol, exchange, date, open, high, low, close, volume) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            equity_rows,
        )

        index_rows = []
        for index_number, item in enumerate(config["home_indices"]):
            for offset, day in enumerate(_dates(120)):
                close = 10_000.0 + index_number * 500.0 + offset * 4.0
                close += 40.0 * math.sin((offset + index_number) / 8.0)
                open_price = close - 12.0
                index_rows.append(
                    (
                        item["symbol"],
                        day,
                        open_price,
                        close + 30.0,
                        open_price - 30.0,
                        close,
                    )
                )
        con.executemany(
            "INSERT INTO index_daily (symbol, date, open, high, low, close) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            index_rows,
        )

        benchmark_rows = []
        series_keys = [
            series["key"] for group in config["benchmarks"] for series in group["series"]
        ]
        for series_number, key in enumerate(series_keys):
            for offset, day in enumerate(_dates(120)):
                value = 4.0 + series_number * 0.25 + offset * 0.002
                value += 0.05 * math.sin(offset / 10.0)
                benchmark_rows.append((key, day, value))
        con.executemany(
            "INSERT INTO benchmark_observations (series_key, date, value) VALUES (?, ?, ?)",
            benchmark_rows,
        )

        macro_rows = [
            (item["key"], "2025-01", 50.0 + number)
            for number, item in enumerate(config["macro_indicators"])
        ]
        con.executemany(
            "INSERT INTO macro_observations (series_key, period, value) VALUES (?, ?, ?)",
            macro_rows,
        )

        # React StrictMode intentionally repeats the three Equity effects.
        # Populate their cache entries serially through the real service so a
        # cold-cache duplicate insert cannot make this UI journey nondeterministic.
        analytics.get_var(con, "INFY", "historical", 0.99)
        analytics.get_volatility(con, "INFY", "ewma")
        analytics.get_var_backtest(con, "INFY", 0.99)

    return {
        "db": str(get_db_path()),
        "equity_bars": len(equity_rows),
        "index_bars": len(index_rows),
        "benchmark_points": len(benchmark_rows),
        "macro_points": len(macro_rows),
        "analytics_cached": 3,
    }


if __name__ == "__main__":
    print(json.dumps(seed(), sort_keys=True))
