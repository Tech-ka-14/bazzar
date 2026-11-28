"""Daily OHLCV puller for all active securities.

Rate-limit policy (db_config.json -> fetch_policy):
  * daily timeframe only (interval "D" is hardcoded in the providers)
  * symbols processed in STRICT alphabetical order
  * after each symbol completes, fetch_checkpoint (job="daily_equity") is
    upserted with that symbol; an interrupted run resumes at the symbol
    after the checkpoint
  * weekends/holidays need no calendar — providers simply return no rows

Provider selection (P3): ``--provider {kite,openalgo,nse_bhavcopy}`` or the
MARKET_DATA_PROVIDER setting (default openalgo). Per-symbol failures skip the
symbol, advance the checkpoint, and mark the run "partial"; an auth failure
(``ProviderAuthRequired``) aborts the whole run — re-authenticate, then rerun
(the checkpoint resumes where it stopped).

Producer/consumer overlap (P8-A): one daemon producer thread performs the
rate-limited network fetches (at most FETCH_AHEAD symbols ahead, bounded
queue) while the main thread validates + upserts the previous symbol's bars.
Hard guarantees preserved exactly:
  * checkpoints are written in strict SYMBOL ORDER — results are buffered
    and consumed through the contiguous completed prefix only;
  * a per-symbol failure still advances the checkpoint past that symbol and
    marks the run partial (unchanged semantics);
  * ``ProviderAuthRequired`` aborts the run: symbols after the failed one are
    never fetched, the checkpoint stays at the last completed symbol;
  * only the main thread touches DuckDB — the producer does network I/O only.

CLI:
    python3 -m backend.fetch_daily [--start YYYY-MM-DD] [--end YYYY-MM-DD]
                                   [--provider kite|openalgo|nse_bhavcopy]
"""

from __future__ import annotations

import argparse
import datetime as dt
import queue
import sys
import threading
from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from .db import get_connection, initialize_database, load_config
from .ingestion import RunHandle, ingestion_run
from .providers import PROVIDERS, ProviderAuthRequired, ProviderError, get_provider
from .providers.openalgo import CredentialsNotConfigured
from .validation import upsert_daily_ohlcv

JOB = "daily_equity"

# Bounded prefetch depth: the producer may run at most this many network
# fetches ahead of the consumer. Small on purpose — deeper buffering only
# helps if validation+upsert is slower than the rate-limited fetch.
FETCH_AHEAD = 4

_SENTINEL: Any = object()


@dataclass
class _FetchResult:
    """One symbol's fetch outcome, tagged with its position in ``todo``."""

    idx: int
    symbol: str
    exchange: str
    bars: list[dict] | None = None
    error: Exception | None = None


def _put(out: queue.Queue[Any], item: Any, stop: threading.Event) -> bool:
    """Blocking put that gives up once ``stop`` is set (consumer aborted)."""
    while not stop.is_set():
        try:
            out.put(item, timeout=0.1)
            return True
        except queue.Full:
            continue
    return False


def _producer(
    todo: list[tuple[str, str]],
    provider: Any,
    start: str,
    end: str,
    out: queue.Queue[Any],
    stop: threading.Event,
) -> None:
    """Fetch symbols in strict order; network I/O only, never touches the DB.

    Auth failure enqueues the failure for the ordered consumer and stops
    production — no further symbols are fetched on a dead session.
    """
    try:
        for idx, (symbol, exchange) in enumerate(todo):
            if stop.is_set():
                break
            try:
                bars = provider.history_daily(symbol, exchange, start, end)
                result = _FetchResult(idx, symbol, exchange, bars=bars)
            except ProviderAuthRequired as exc:
                _put(out, _FetchResult(idx, symbol, exchange, error=exc), stop)
                break
            except Exception as exc:  # per-symbol failure: relay, keep going
                result = _FetchResult(idx, symbol, exchange, error=exc)
            if not _put(out, result, stop):
                break
    finally:
        _put(out, _SENTINEL, stop)


def _iter_queue(out: queue.Queue[Any]) -> Iterator[_FetchResult]:
    while True:
        item = out.get()
        if item is _SENTINEL:
            return
        yield item


def consume_in_order(items: Iterable[_FetchResult], handle: Callable[[_FetchResult], None]) -> None:
    """Invoke ``handle`` on results in ascending idx order.

    Results may complete out of order (prefetch); they are buffered and only
    the contiguous completed prefix is consumed, so checkpoints and upserts
    always happen in strict symbol order. Items left after the iterable ends
    (producer stopped early, e.g. auth abort) are flushed in idx order.
    """
    pending: dict[int, _FetchResult] = {}
    next_idx = 0
    for item in items:
        pending[item.idx] = item
        while next_idx in pending:
            handle(pending.pop(next_idx))
            next_idx += 1
    for idx in sorted(pending):
        handle(pending[idx])


def default_start() -> str:
    return (dt.date.today() - dt.timedelta(days=365 * 10)).isoformat()


def get_checkpoint(con, job: str) -> str | None:
    row = con.execute("SELECT last_symbol FROM fetch_checkpoint WHERE job = ?", (job,)).fetchone()
    return row[0] if row else None


def set_checkpoint(con, job: str, symbol: str) -> None:
    con.execute(
        "INSERT INTO fetch_checkpoint (job, last_symbol, updated_at) VALUES (?, ?, now())"
        " ON CONFLICT (job) DO UPDATE SET last_symbol = excluded.last_symbol,"
        " updated_at = excluded.updated_at",
        (job, symbol),
    )


def upsert_bars(con, symbol: str, exchange: str, bars: list[dict]) -> int:
    """Legacy shim — delegates to the validated write path (P2)."""
    written, _ = upsert_daily_ohlcv(con, job=JOB, symbol=symbol, exchange=exchange, bars=bars)
    return written


def pending_symbols(con, job: str) -> list[tuple[str, str]]:
    """Active securities in strict alphabetical order, after the checkpoint."""
    rows = con.execute(
        "SELECT symbol, exchange FROM securities WHERE active ORDER BY symbol"
    ).fetchall()
    last = get_checkpoint(con, job)
    if last is not None:
        rows = [r for r in rows if r[0] > last]
    return rows


def run(start: str, end: str, provider_name: str | None = None) -> int:
    initialize_database()
    config = load_config()
    checkpoint_table = config["fetch_policy"]["checkpoint_table"]
    assert checkpoint_table == "fetch_checkpoint"
    con = get_connection()
    try:
        todo = pending_symbols(con, JOB)
        provider = get_provider(provider_name, con=con)
    finally:
        con.close()
    if not todo:
        print("No active securities to fetch (securities table empty or fully synced).")
        return 0

    print(
        f"Fetching daily OHLCV for {len(todo)} securities ({start} -> {end})"
        f" via provider '{provider.name}', strict alphabetical order, daily only."
    )
    con = get_connection()
    total = 0
    total_rejected = 0
    failed: list[str] = []
    stop = threading.Event()
    fetched: queue.Queue[Any] = queue.Queue(maxsize=FETCH_AHEAD)
    producer = threading.Thread(
        target=_producer,
        args=(todo, provider, start, end, fetched, stop),
        name="fetch-daily-producer",
        daemon=True,
    )
    try:
        with ingestion_run(con, JOB) as run:

            def handle(item: _FetchResult, run: RunHandle = run) -> None:
                nonlocal total, total_rejected
                if item.error is not None:
                    if isinstance(item.error, ProviderAuthRequired):
                        # abort the run — re-authenticate; the checkpoint stays
                        # at the last completed symbol (unchanged semantics).
                        raise item.error
                    failed.append(f"{item.symbol} ({item.error.__class__.__name__})")
                    print(f"  {item.symbol} ({item.exchange}): FAILED — {item.error}; skipping")
                    set_checkpoint(con, JOB, item.symbol)
                    return
                written, rejected = upsert_daily_ohlcv(
                    con, job=JOB, symbol=item.symbol, exchange=item.exchange, bars=item.bars or []
                )
                set_checkpoint(con, JOB, item.symbol)
                run.rows_written += written
                run.rows_rejected += rejected
                total += written
                total_rejected += rejected
                print(
                    f"  {item.symbol} ({item.exchange}): {written} daily bars, {rejected} rejected"
                )

            producer.start()
            consume_in_order(_iter_queue(fetched), handle)
            if failed:
                run.error = f"{len(failed)} symbol(s) failed: {', '.join(failed[:20])}"
    finally:
        stop.set()  # unblock a producer parked on a full queue
        producer.join(timeout=10)
        con.close()
    print(
        f"Done. {total} bars upserted across {len(todo) - len(failed)} symbols"
        f" ({total_rejected} rows quarantined in data_rejects"
        f"{f', {len(failed)} symbol(s) failed' if failed else ''})."
    )
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m backend.fetch_daily",
        description="Fetch daily OHLCV for all active securities (alphabetical,"
        " checkpointed, daily interval only).",
    )
    parser.add_argument(
        "--start", default=default_start(), help="start date YYYY-MM-DD (default: 10 years ago)"
    )
    parser.add_argument(
        "--end", default=dt.date.today().isoformat(), help="end date YYYY-MM-DD (default: today)"
    )
    parser.add_argument(
        "--provider",
        choices=PROVIDERS,
        default=None,
        help="market-data provider (default: MARKET_DATA_PROVIDER setting, 'openalgo')",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return run(args.start, args.end, provider_name=args.provider)
    except CredentialsNotConfigured as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except ProviderAuthRequired as exc:
        print(
            f"error: {exc}\nRe-authenticate, then rerun — the checkpoint resumes.", file=sys.stderr
        )
        return 3
    except ProviderError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
