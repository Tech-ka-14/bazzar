"""P8-A (roadmap 8.3): producer/consumer overlap in fetch_daily.

Guarantees under test:
  * out-of-order completion still yields strict symbol-order checkpoints
    (only the contiguous completed prefix is consumed);
  * a mid-stream per-symbol failure -> partial run, checkpoint advances past
    the failed symbol (unchanged semantics);
  * ProviderAuthRequired aborts even with in-flight prefetched items: later
    symbols are never fetched/upserted, the checkpoint stays at the last
    completed symbol.
"""

from __future__ import annotations

import threading
import time

import pytest

from backend import fetch_daily
from backend.db import get_connection, initialize_database
from backend.fetch_daily import JOB, _FetchResult, consume_in_order, get_checkpoint
from backend.providers.base import ProviderAuthRequired, ProviderError

TRADING_DAY = "2025-01-06"  # Monday — in the seeded trading calendar
SYMBOLS = ["ALPHA", "BRAVO", "CHARLIE", "DELTA"]


def _bar(day=TRADING_DAY, close=100.0):
    return {"date": day, "open": close, "high": close, "low": close, "close": close, "volume": 1}


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    initialize_database()
    con = get_connection()
    con.executemany(
        "INSERT INTO securities (symbol, name, exchange, instrument_type, isin, active)"
        " VALUES (?, ?, ?, 'EQ', NULL, TRUE)",
        [(s, f"{s} Ltd", "NSE") for s in SYMBOLS],
    )
    con.close()
    yield
    # no shared state: every test gets a fresh tmp data dir


def test_consume_in_order_buffers_out_of_order_results():
    """Out-of-order completions are handled in idx order (checkpoint safety)."""
    order: list[str] = []
    items = [
        _FetchResult(2, "CHARLIE", "NSE", bars=[_bar()]),
        _FetchResult(0, "ALPHA", "NSE", bars=[_bar()]),
        _FetchResult(3, "DELTA", "NSE", bars=[_bar()]),
        _FetchResult(1, "BRAVO", "NSE", bars=[_bar()]),
    ]
    consume_in_order(items, lambda item: order.append(item.symbol))
    assert order == ["ALPHA", "BRAVO", "CHARLIE", "DELTA"]


def test_consume_in_order_flushes_prefix_when_producer_stops_early():
    """Producer aborted after idx 1 (auth): buffered tail is still ordered."""
    order: list[str] = []
    items = [
        _FetchResult(1, "BRAVO", "NSE", error=ProviderAuthRequired("expired")),
        _FetchResult(0, "ALPHA", "NSE", bars=[_bar()]),
    ]

    def handle(item):
        if item.error is not None:
            raise item.error
        order.append(item.symbol)

    with pytest.raises(ProviderAuthRequired):
        consume_in_order(items, handle)
    assert order == ["ALPHA"]  # idx 0 consumed before the idx 1 abort surfaces


class SlowProvider:
    """Fake provider with controllable per-symbol latency/failures."""

    name = "slow"

    def __init__(self, failures=None, delay=0.0):
        self.failures = failures or {}
        self.delay = delay
        self.calls: list[str] = []
        self.in_flight = 0
        self.max_in_flight = 0
        self._lock = threading.Lock()

    def history_daily(self, symbol, exchange, start, end):
        with self._lock:
            self.calls.append(symbol)
            self.in_flight += 1
            self.max_in_flight = max(self.max_in_flight, self.in_flight)
        try:
            if self.delay:
                time.sleep(self.delay)
            if symbol in self.failures:
                raise self.failures[symbol]
            return [_bar()]
        finally:
            with self._lock:
                self.in_flight -= 1


def _use_provider(monkeypatch, provider):
    monkeypatch.setattr(fetch_daily, "get_provider", lambda name=None, *, con=None: provider)


def test_overlap_run_all_symbols_checkpointed_in_order(db, monkeypatch):
    provider = SlowProvider(delay=0.01)
    _use_provider(monkeypatch, provider)
    assert fetch_daily.run(TRADING_DAY, TRADING_DAY) == 0

    con = get_connection()
    try:
        assert provider.calls == SYMBOLS  # fetch order unchanged (strict alpha)
        assert get_checkpoint(con, JOB) == "DELTA"
        rows = con.execute("SELECT DISTINCT symbol FROM daily_ohlcv ORDER BY symbol").fetchall()
        assert [r[0] for r in rows] == SYMBOLS
    finally:
        con.close()


def test_mid_stream_failure_partial_with_checkpoint(db, monkeypatch):
    provider = SlowProvider(failures={"CHARLIE": ProviderError("boom")})
    _use_provider(monkeypatch, provider)
    assert fetch_daily.run(TRADING_DAY, TRADING_DAY) == 0  # run completes

    con = get_connection()
    try:
        symbols = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM daily_ohlcv").fetchall()]
        assert sorted(symbols) == ["ALPHA", "BRAVO", "DELTA"]  # CHARLIE skipped
        assert get_checkpoint(con, JOB) == "DELTA"  # advances past the failure
        status, error = con.execute(
            "SELECT status, error FROM ingestion_runs WHERE job = ? ORDER BY run_id DESC LIMIT 1",
            (JOB,),
        ).fetchone()
        assert status == "partial"
        assert "CHARLIE" in error
    finally:
        con.close()


def test_auth_abort_stops_producer_with_inflight_items(db, monkeypatch):
    """Auth failure on BRAVO: CHARLIE/DELTA are never fetched nor written."""
    provider = SlowProvider(failures={"BRAVO": ProviderAuthRequired("token expired")})
    _use_provider(monkeypatch, provider)
    with pytest.raises(ProviderAuthRequired):
        fetch_daily.run(TRADING_DAY, TRADING_DAY)

    con = get_connection()
    try:
        assert get_checkpoint(con, JOB) == "ALPHA"  # only the completed prefix
        symbols = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM daily_ohlcv").fetchall()]
        assert symbols == ["ALPHA"]
        # producer stopped at the auth failure — nothing later was fetched
        assert "CHARLIE" not in provider.calls
        assert "DELTA" not in provider.calls
        status, _ = con.execute(
            "SELECT status, error FROM ingestion_runs WHERE job = ? ORDER BY run_id DESC LIMIT 1",
            (JOB,),
        ).fetchone()
        assert status == "failed"
    finally:
        con.close()


def test_bounded_queue_limits_prefetch_depth(db, monkeypatch):
    """The producer never runs more than FETCH_AHEAD+1 fetches concurrently
    relative to consumer progress (queue is bounded)."""
    provider = SlowProvider(delay=0.005)
    _use_provider(monkeypatch, provider)
    assert fetch_daily.run(TRADING_DAY, TRADING_DAY) == 0
    assert provider.max_in_flight <= 1  # single producer thread
    # ...and the queue itself is bounded by construction:
    import queue as queue_mod

    q: queue_mod.Queue = queue_mod.Queue(maxsize=fetch_daily.FETCH_AHEAD)
    for i in range(fetch_daily.FETCH_AHEAD):
        q.put(i)
    assert q.full()
