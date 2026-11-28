# Scaling path — design now, build later (P9, roadmap 9.1)

Bazzar Terminal is a **personal-use, single-user desktop app**. It does not need
horizontal scale, and this document is deliberately *not* an implementation plan
for it. The purpose is to record which levers exist, in the order they would be
pulled, and to confirm that the seams built in P3 (provider interface) and P5
(versioned API + bearer auth) mean none of them require a rewrite.

**Current scale envelope** (measured in P8, see `docs/PERF.md`): a full NSE
universe (~5,000 symbols × 250 trading days × 10 years ≈ 12.5M daily bars) is
single-digit GB in DuckDB/parquet and serves reads in single-digit ms. None of
the levers below are needed at this scale. Pull a lever only when its trigger
actually occurs.

---

## Lever 1 — DuckDB → Postgres / TimescaleDB

**Trigger:** concurrent multi-process writes, the DB outgrowing the laptop's
disk/RAM comfort zone, or sharing one store across machines.

**Seam that already exists:** every connection comes from
`backend/db.py:get_connection()`, and the whole schema is created from the
single config file `backend/db_config.json`. SQL lives inside backend modules
(`macro.py`, `benchmarks.py`, `validation.py`, `reconcile.py`,
`analytics.py`, …) behind plain functions — the API layer never writes SQL.

**What a swap would actually involve (honest list):**
- Replace the connection factory with a PG pool; keep function signatures.
- Dialect audit: `unnest(?::VARCHAR[])` (sync_instruments), `QUALIFY`
  (health/data), `read_parquet` / `EXPORT DATABASE` (history_export, backup)
  are DuckDB-specific. ON CONFLICT upserts and the pandas set-based write path
  translate almost verbatim (PG: `INSERT ... SELECT` + `psycopg`/`COPY`).
- TimescaleDB hypertables on `(symbol, date)` map 1:1 onto the existing
  partition-friendly layout; the yearly parquet exports stay as the archive.
- Migrations `0001`–`0005` need a PG dialect pass; the runner concept
  (versioned SQL files) is unchanged.

## Lever 2 — APScheduler → a real queue (arq / Dramatiq + Redis)

**Trigger:** jobs start overlapping or must survive sidecar restarts beyond
what the persisted APScheduler job store (P10) provides.

**Seam that already exists:** every job is an independent CLI module with
checkpointed, idempotent writes — `python -m backend.fetch_daily`,
`backend.sources.sync_all`, `backend.reconcile`, `backend.backup`,
`backend.history_export`. A queue worker just invokes the same entry points;
checkpointing (P2/P8) already makes re-runs safe. No in-process state is
shared between jobs, so moving them to workers is mechanical.

## Lever 3 — Sidecar → standalone service (home server)

**Trigger:** you want the terminal reachable from a browser on another device,
or the data layer running on an always-on machine.

**Seams that already exist (P5):** the API is versioned under `/api/v1` with a
uniform error envelope, every request already requires a bearer token
(`BAZZAR_API_TOKEN`), and the renderer reads its base URL from
`VITE_API_BASE` — pointing it at another host is configuration, not code.

**What would need to change (deliberately not built today):**
- Bind host is hard-coded `127.0.0.1` (SPEC security rule) → make it a setting,
  keep localhost the default.
- Put the service behind a TLS reverse proxy; a per-launch random token is
  right for a local sidecar but a server deployment wants a static, rotated
  secret and HTTPS-only transport.
- CORS allowlist gains the new origin explicitly (never `*`).

## Lever 4 — Multi-user

**Trigger:** more than one person runs against one deployment. (For personal
use: probably never.)

**Seams that already exist:** `MarketDataProvider` is a Protocol (P3) — a
per-user provider instance is just construction-time wiring. Kite credentials
live in the OS keyring under `SERVICE_NAME = "bazzar-terminal"`; namespacing
the service per user gives credential isolation without touching the provider
code. Per-user DuckDB files are already parameterised by `BAZZAR_DATA_DIR`.

**What does not exist and would be added only then:** a user model, per-user
API tokens, and per-user quotas on the analytics/fetch endpoints.

---

## Non-goals (explicit)

No Kubernetes, no horizontal autoscaling, no microservice split. The quant
library is pure functions and parallelises with a process pool long before it
needs a cluster. If any lever above is ever pulled, the API contract
(`/api/v1` + envelope + asOf/source fields) is the compatibility boundary and
must not change shape — that is what keeps the renderer working unchanged.
