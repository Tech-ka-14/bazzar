"""Write-path validation for market data.

Every external write goes through these validators before touching the
database. Invalid rows are NEVER silently dropped and NEVER crash a run:
they are quarantined into the ``data_rejects`` table (migration 0002) with
the job name, target table, full payload (JSON) and a human-readable reason.

OHLCV bar rules (daily bars, equities and indices):
  * all required fields present and non-null
  * prices strictly positive
  * high >= low
  * low <= open <= high and low <= close <= high
  * volume >= 0 when present (indices carry no volume)
  * date not in the future
  * no duplicate (symbol, exchange, date) inside one batch
  * date must be a known trading day when it falls inside the seeded
    trading-calendar coverage window (outside coverage: not checked)
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Any

import duckdb
import pandas as pd

from .calendar import DEFAULT_EXCHANGE

_PRICE_FIELDS = ("open", "high", "low", "close")

# Calendar verdict for one date: (is_trading_day, holiday_name).
_CalendarMap = dict[dt.date, tuple[bool, str | None]]


def _load_calendar_window(
    con: duckdb.DuckDBPyConnection,
    days: list[dt.date],
    exchange: str,
) -> _CalendarMap:
    """Batch-load trading-calendar verdicts for [min(days), max(days)].

    P8-A: the write path used to run one SQL round-trip per bar
    (``is_trading_day``); one range query per batch is ~50x cheaper at
    365+ bars/symbol and semantically identical — dates with no calendar
    row stay UNKNOWN (never rejected on calendar grounds).
    """
    if not days:
        return {}
    rows = con.execute(
        "SELECT date, is_trading_day, holiday_name FROM trading_calendar"
        " WHERE exchange = ? AND date BETWEEN ? AND ?",
        (exchange, min(days).isoformat(), max(days).isoformat()),
    ).fetchall()
    return {row[0]: (bool(row[1]), row[2]) for row in rows}


@dataclass(frozen=True)
class Reject:
    """One row that failed validation, with the reason."""

    payload: dict[str, Any]
    reason: str


def _parse_date(value: Any) -> dt.date | None:
    if isinstance(value, dt.date):
        return value
    try:
        return dt.date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def validate_bars(
    bars: Iterable[dict[str, Any]],
    *,
    symbol: str,
    exchange: str,
    con: duckdb.DuckDBPyConnection | None = None,
    volume_optional: bool = False,
    calendar_exchange: str = DEFAULT_EXCHANGE,
    today: dt.date | None = None,
) -> tuple[list[dict[str, Any]], list[Reject]]:
    """Split a batch of OHLCV bars into (valid, rejects).

    ``con`` enables the trading-calendar check; without it only structural
    rules are applied. ``today`` is injectable for tests.
    """
    today = today or dt.date.today()
    bars = list(bars)
    valid: list[dict[str, Any]] = []
    rejects: list[Reject] = []
    seen_dates: set[dt.date] = set()

    calendar: _CalendarMap | None = None
    if con is not None:
        days = [d for d in (_parse_date(b.get("date")) for b in bars) if d is not None]
        calendar = _load_calendar_window(con, days, calendar_exchange)

    for bar in bars:
        reason = _check_bar(
            bar,
            volume_optional=volume_optional,
            today=today,
            seen_dates=seen_dates,
            calendar=calendar,
        )
        if reason is None:
            seen_dates.add(_parse_date(bar["date"]))  # type: ignore[arg-type]
            valid.append(bar)
        else:
            rejects.append(
                Reject(payload={"symbol": symbol, "exchange": exchange, **bar}, reason=reason)
            )
    return valid, rejects


def _check_bar(
    bar: dict[str, Any],
    *,
    volume_optional: bool,
    today: dt.date,
    seen_dates: set[dt.date],
    calendar: _CalendarMap | None,
) -> str | None:
    required = ["date", *_PRICE_FIELDS] + ([] if volume_optional else ["volume"])
    for field in required:
        if field not in bar or bar[field] is None:
            return f"missing field: {field}"

    day = _parse_date(bar["date"])
    if day is None:
        return f"unparseable date: {bar['date']!r}"
    if day > today:
        return f"future date: {day.isoformat()}"
    if day in seen_dates:
        return f"duplicate date in batch: {day.isoformat()}"

    try:
        open_, high, low, close = (float(bar[f]) for f in _PRICE_FIELDS)
    except (TypeError, ValueError):
        return "non-numeric price field"
    if min(open_, high, low, close) <= 0:
        return "non-positive price"
    if high < low:
        return f"high ({high}) < low ({low})"
    if not low <= open_ <= high:
        return f"open ({open_}) outside [low, high] = [{low}, {high}]"
    if not low <= close <= high:
        return f"close ({close}) outside [low, high] = [{low}, {high}]"

    volume = bar.get("volume")
    if volume is not None:
        try:
            if int(volume) < 0:
                return f"negative volume: {volume}"
        except (TypeError, ValueError):
            return f"non-numeric volume: {volume!r}"

    if calendar is not None:
        entry = calendar.get(day)
        if entry is not None and not entry[0]:
            name = entry[1] or "non-trading day"
            return f"non-trading day: {day.isoformat()} ({name})"
    return None


def quarantine_rejects(
    con: duckdb.DuckDBPyConnection,
    *,
    job: str,
    table_name: str,
    rejects: Iterable[Reject],
) -> int:
    """Write rejected rows to data_rejects. Returns the number quarantined."""
    rejects = list(rejects)
    if not rejects:
        return 0
    con.executemany(
        "INSERT INTO data_rejects (job, table_name, payload, reason) VALUES (?, ?, ?, ?)",
        [(job, table_name, json.dumps(r.payload, default=str), r.reason) for r in rejects],
    )
    return len(rejects)


def _sorted_by_date(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Order a validated batch by date (P8-A).

    All bars in one upsert batch share (symbol, exchange), so date order ==
    (symbol, exchange, date) primary-key order. Writing PK-ordered rows keeps
    DuckDB's per-row-group zone maps tight for range scans. All dates in a
    validated batch parse, so the key is total.
    """
    return sorted(bars, key=lambda b: _parse_date(b["date"]) or dt.date.min)


def upsert_daily_ohlcv(
    con: duckdb.DuckDBPyConnection,
    *,
    job: str,
    symbol: str,
    exchange: str,
    bars: list[dict[str, Any]],
) -> tuple[int, int]:
    """Validate then idempotently upsert equity daily bars.

    Returns (rows_written, rows_rejected). Rejects are quarantined.

    P8-A: the write itself is one set-based ``INSERT ... SELECT ... FROM
    bars_df ON CONFLICT`` over a pandas DataFrame (DuckDB scans the frame
    zero-copy) instead of a row-at-a-time ``executemany`` — measured ~200x
    faster per batch (docs/PERF.md) with identical idempotent semantics:
    same primary key, same ON CONFLICT update, same validated rows.
    """
    valid, rejects = validate_bars(bars, symbol=symbol, exchange=exchange, con=con)
    quarantine_rejects(con, job=job, table_name="daily_ohlcv", rejects=rejects)
    valid = _sorted_by_date(valid)
    if valid:
        # Referenced by name in the SQL below via DuckDB's replacement scan.
        bars_df = pd.DataFrame(  # noqa: F841
            {
                "symbol": symbol,
                "exchange": exchange,
                "date": [_parse_date(b["date"]) for b in valid],
                "open": [float(b["open"]) for b in valid],
                "high": [float(b["high"]) for b in valid],
                "low": [float(b["low"]) for b in valid],
                "close": [float(b["close"]) for b in valid],
                "volume": [int(b["volume"]) for b in valid],
            }
        )
        con.execute(
            "INSERT INTO daily_ohlcv"
            " SELECT symbol, exchange, date, open, high, low, close, volume FROM bars_df"
            " ON CONFLICT (symbol, exchange, date) DO UPDATE SET open = excluded.open,"
            " high = excluded.high, low = excluded.low, close = excluded.close,"
            " volume = excluded.volume"
        )
    return len(valid), len(rejects)


def upsert_index_daily(
    con: duckdb.DuckDBPyConnection,
    *,
    job: str,
    symbol: str,
    exchange: str,
    bars: list[dict[str, Any]],
) -> tuple[int, int]:
    """Validate then idempotently upsert index daily bars (no volume column)."""
    valid, rejects = validate_bars(
        bars, symbol=symbol, exchange=exchange, con=con, volume_optional=True
    )
    quarantine_rejects(con, job=job, table_name="index_daily", rejects=rejects)
    valid = _sorted_by_date(valid)
    if valid:
        # Referenced by name in the SQL below via DuckDB's replacement scan.
        bars_df = pd.DataFrame(  # noqa: F841
            {
                "symbol": symbol,
                "date": [_parse_date(b["date"]) for b in valid],
                "open": [float(b["open"]) for b in valid],
                "high": [float(b["high"]) for b in valid],
                "low": [float(b["low"]) for b in valid],
                "close": [float(b["close"]) for b in valid],
            }
        )
        con.execute(
            "INSERT INTO index_daily SELECT symbol, date, open, high, low, close FROM bars_df"
            " ON CONFLICT (symbol, date) DO UPDATE SET open = excluded.open,"
            " high = excluded.high, low = excluded.low, close = excluded.close"
        )
    return len(valid), len(rejects)
