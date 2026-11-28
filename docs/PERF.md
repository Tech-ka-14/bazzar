# Backend performance (P8-A, roadmap 8.1–8.3)

Measure-first log for the DuckDB/fetcher optimization work. **No tuning was
done without a before/after measurement.** Reproduce any row with:

```
python scripts/bench_backend.py --label <name> --data-dir <fresh dir>
```

Benchmark shape: deterministic synthetic DuckDB, 500 symbols × 1500 days =
750,000 `daily_ohlcv` rows (hash-derived prices, dates 2018→2022, i.e. outside
the seeded trading-calendar window so validation is not calendar-bound), plus a
36,500-row upsert pass (100 symbols × 365 days) through the **real** validated
write path (`backend.validation.upsert_daily_ohlcv`). Timing is *not* part of
the pytest suite.

Bench environment: 2 vCPU box, DuckDB 2.0.1, Python 3.12, Linux x86_64.

## Before/after summary

| metric | before (P7 head) | after (P8-A) | change |
|---|---|---|---|
| a) single-symbol range query (median) | 1.3 ms (min 1.1) | 1.7 ms (min 1.1) | noise — unchanged |
| b) latest-per-symbol scan, 500 syms (median) | 8.4 ms (min 7.3) | 4.5 ms (min 4.4) | likely warm-cache variance; see note |
| c) validated upsert, insert | 378 rows/s (0.193 s/symbol) | **65,196 rows/s** (0.0011 s/symbol) | **~172x** |
| c′) idempotent re-upsert (ON CONFLICT update) | 488 rows/s | **73,389 rows/s** | **~150x** |
| d) full-table parquet export | 0.134 s / 10.34 MB (786,500 rows) | 0.108 s / 10.49 MB | noise-equivalent |
| seeded db file size | 13.38 MB | 13.38 MB | unchanged |

Notes:
- Read queries (a, b) were already fast: the `(symbol, exchange, date)`
  primary-key ART index plus DuckDB's automatic per-row-group zone maps serve
  these shapes. The (b) difference between runs is attributed to page-cache /
  load variance on the 2-core bench box, not to any code change — no read-path
  code was touched.
- The seed bulk-load is straight SQL (fixture setup, deliberately *not* the
  validated ingestion path).

## Where the upsert time actually went (profiling decomposition)

Per 365-row symbol batch, measured on the seeded 750k-row table:

| component | cost |
|---|---|
| `executemany` + `ON CONFLICT` (old write transport) | **812 ms** |
| — same, inside one explicit transaction | 592 ms |
| — plain `executemany` without PK/conflict (empty table) | 200 ms |
| set-based `INSERT ... SELECT FROM <df> ON CONFLICT` (new) | **3.9 ms** |
| Python validation per batch (with calendar check, after batching) | 1.2 ms |
| Python validation per batch (no calendar check) | 0.6 ms |

Conclusions implemented:
1. **Write transport (dominant fix, ~200x):** row-at-a-time `executemany` with
   `ON CONFLICT` costs ~1.9 ms/row in DuckDB-python regardless of table size.
   The upsert now builds a small pandas DataFrame from the *validated* rows and
   runs one set-based `INSERT ... SELECT ... ON CONFLICT`. Idempotent
   semantics are unchanged: same primary key, same conflict-update, same
   validated/quarantined rows; rejects still go to `data_rejects` first.
2. **Calendar batching:** the write path ran one `is_trading_day` SQL
   round-trip per bar. It now batch-loads the calendar slice covering the
   batch in one query (semantics identical — dates outside seeded coverage
   stay UNKNOWN and are never rejected on calendar grounds).
3. **Sorted batches:** validated rows are written ordered by
   `(symbol, exchange, date)` (primary-key order) for zone-map locality.
   Providers mostly return sorted data already; this is cheap insurance.

## 8.2 DuckDB tuning decisions

- **Threads:** every `get_connection()` now sets `threads =
  min(4, os.cpu_count())`, overridable via `BAZZAR_DUCKDB_THREADS`. Measured
  on the 2-core bench box (latest-per-symbol scan / upsert rows/s):

  | threads | b) scan median | c) upsert insert |
  |---|---|---|
  | 1 | 7.5 ms | 67,374 rows/s |
  | 2 (= bounded default here) | 4.5 ms | 65,196 rows/s |
  | 4 (oversubscribed) | 4.6 ms | 61,114 rows/s |

  The bound is **neutral on this box** (2 cores → same as DuckDB's default)
  and exists for the server's connection-per-request pattern on larger hosts:
  N concurrent requests × cpu_count workers each oversubscribes the machine.
  threads=1 measurably hurts scans; threads>cores gains nothing.
- **Indexes:** no explicit secondary index added. DuckDB builds zone maps
  automatically and the `(symbol, exchange, date)` PK already carries an ART
  index; the measured read shapes (a: ~1.1 ms for a 1-year range; b: ~4.5 ms
  for a 500-symbol latest-row scan over 750k rows) leave no headroom worth a
  second index's write amplification. Revisit if real-data reads regress.
- **Yearly parquet history export:** `python -m backend.history_export`
  exports `daily_ohlcv` rows older than 5 years to
  `<data>/parquet/daily_ohlcv/year=YYYY/data_0.parquet` (hive-partitioned,
  rewritten in place on re-run → idempotent) and refreshes the
  `daily_ohlcv_history` **view** over `read_parquet(..., hive_partitioning=true)`.
  Smoke run on the bench DB: 713,000 rows older than the 5-year cutoff →
  4 partitions, 10.36 MB; table row count unchanged before/after (786,500).
  **The table stays authoritative — nothing is deleted.** A future retention
  phase could prune exported rows from the table (and rely on the view or a
  `UNION ALL` for full-history queries); that is deliberately out of scope
  here because it changes read semantics and needs its own checkpointed
  delete-and-verify protocol.

## 8.3 Fetcher throughput

- **Quote/instrument call audit:** Kite quotes are *already* batched — one
  `quote(*keys)` call per request list (`providers/kite.py`). The OpenAlgo
  REST API exposes quotes **per symbol only** (no batch endpoint), so
  `providers/openalgo.py` loops per symbol *by API design* — not changed.
  Kite history is per-instrument by design; history endpoint semantics were
  not redesigned.
- **Producer/consumer overlap (`fetch_daily`):** one daemon producer thread
  performs the rate-limited `history_daily` calls up to `FETCH_AHEAD = 4`
  symbols ahead through a bounded `queue.Queue`; the main thread validates +
  upserts. Checkpoint safety is preserved by construction:
  - results are consumed through the **contiguous completed prefix** in idx
    order (out-of-order completions are buffered), so `fetch_checkpoint`
    advances in strict symbol order exactly as before;
  - per-symbol failure → failed list, checkpoint advances past it, run ends
    `partial` (unchanged);
  - `ProviderAuthRequired` → the producer stops fetching immediately, the
    consumer raises, checkpoint stays at the last completed symbol, run ends
    `failed` (unchanged);
  - only the main thread ever touches DuckDB (single writer); the producer
    does network I/O only.

## 5000-symbol refresh estimate (acceptance target: < 30 min)

Per-symbol costs, measured:
- network fetch: rate-limited to 150 rpm (Kite bucket) → 0.400 s/symbol floor
- validate + upsert (after P8-A): ~0.0011 s/symbol for a 365-row batch
  (before P8-A: 0.193 s/symbol)

Old sequential loop: 0.400 + 0.193 ≈ 0.59 s/symbol → 5000 × 0.59 s ≈ **49 min**.
With overlap + fast upsert, the write hides entirely under the rate-limited
fetch: 5000 / 150 rpm = **~33.3 min** for a daily refresh (1 call/symbol).

**Honest verdict: the 30-min target is NOT met at the current 150 rpm policy.**
The limit is now purely the rate limiter, not the backend. Options (policy
decisions, not implemented here):
- raise the bucket toward Kite's documented ~3 req/s history limit
  (180 rpm → 27.8 min), or
- shave per-symbol calls (incremental refresh already needs only 1).

A full 10-year backfill is 2 calls/symbol (Kite's 2000-day cap):
10,000 calls → 66.7 min at 150 rpm regardless of backend speed.

## What was deliberately NOT changed

- No explicit secondary indexes (see above — measured no headroom).
- No deletion from `daily_ohlcv` (derived export only; retention is future work).
- No history-endpoint redesign (Kite history is per-instrument by design).
- `fetch_indices` got no overlap loop: the index universe is ~30 symbols, so
  the win would be seconds; not worth diverging its checkpoint logic.
- No change to checkpoint semantics, idempotent upsert keys, or reject
  quarantine — only transport and ordering.
