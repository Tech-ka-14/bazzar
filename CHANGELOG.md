# Changelog

All notable changes to Bazzar Terminal. Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
versioning: [SemVer](https://semver.org/).

## [2.0.0] - 2026-10-12

### Added (P11-A — system observability, roadmap 11.3)
- Authenticated `GET /api/v1/system/status` reports DuckDB size/file name,
  scheduler jobs and last runs, real table freshness, and non-secret provider
  state; empty databases remain a valid empty status.
- Authenticated diagnostics ZIP export with health/status, migrations, bounded
  scheduler/data-quality audit tails, and size-capped rotated log tails.
- Lazy **System** renderer tab with status cards, job/freshness tables, stale
  highlighting, explicit loading/empty/error states, and blob-based diagnostics
  download.
- JSON logs now rotate at `logs/bazzar.log` (5 MB, five backups) beside console
  output, with credential-pattern redaction and a second exact-secret scrub for
  diagnostics bundles; `.env` and keyring/database exports are never included.
- Eight offline backend tests and four jsdom tests cover empty/seeded status,
  ZIP contents, auth, planted-secret redaction, log setup, and the System UI.

### Added (P11-B — packaging, release automation and operations)
- Deterministic, allowlisted installer payload staging now ships the real
  `backend/` (migrations, providers, sources and seed calendar), all 187 quant
  Python modules, Electron runtime files, built `dist/`, requirements and config
  templates. Tests, docs, caches, local data/logs, credentials and legacy
  archives are excluded; `scripts/verify-payload.cjs` verifies the exact file
  set and byte-for-byte copies on every payload preparation.
- Staged `docs/ci/release.yml` builds the frontend and Windows unpacked app on
  `v*` tags, compiles/uploads the NSIS installer, then updates and commits the
  release version and ISO publication time in `electron/update-manifest.json`
  on `main` after a successful upload.
- Rewritten Kite Connect quickstart covers API-key/secret setup, daily Connect,
  initial instrument/equity/index/macro sync and scheduler handoff. New
  `docs/RUNBOOKS.md` documents data quality, auth expiry, stale macro data,
  scheduler catch-up, backup/restore, logs and redacted diagnostics.

### Changed (P11-B — release)
- Version bumped to **2.0.0** (`package.json`, `pyproject.toml`). The release
  workflow remains staged under `docs/ci/` until a maintainer copies it to
  `.github/workflows/`; its Windows link and workflow-authored commit require a
  GitHub runner.

## [1.12.0] - 2026-10-12

### Added (P10-C — E2E harness and release wrap, roadmap 10.1)
- Pinned Playwright runner with two projects sharing one deterministic offline
  terminal journey: CI-friendly **web** (temporary seeded DuckDB + FastAPI +
  Vite + Chromium) and full-fidelity **electron** (`_electron.launch` with the
  real production renderer and authenticated Python sidecar).
- The journey verifies liveness/readiness, Home/Indices/Benchmarks/Equity,
  dictionary search, decoded non-empty chart blobs, Kite-not-configured and no
  console/page errors; Electron additionally fails on any HTTP 401 so the
  per-launch bearer handshake is exercised rather than mocked.
- `npm run test:e2e`, `npm run test:e2e:electron`, compile/list support, isolated
  process/data cleanup, HTML reports and failure traces. A staged Ubuntu
  `docs/ci/e2e.yml` installs Chromium, runs web mode and uploads diagnostics.
- Completed the SPEC testing pyramid and README test commands for pytest with
  branch coverage, vitest, and both E2E modes.

### Changed (P10-C — release)
- Version bumped to **1.12.0** (`package.json`, `pyproject.toml`).

### Added (P10-B — fault injection, integration tests and coverage)
- Offline fault-injection scenarios cover Kite retry exhaustion and mid-fetch
  token expiry, malformed/empty source payloads, DuckDB lock failures, HTTP
  error envelopes, scheduler survival, audit status and checkpoint semantics.
- Sanitized recorded Kite history and zipped NSE bhavcopy responses now drive
  the real provider → validation → DuckDB upsert → checkpoint pipeline, including
  idempotent replay and quarantine of a deliberately corrupt OHLC row.
- Branch-aware `pytest-cov` configuration and a documented backend + quant
  coverage command make coverage measurable without excluding difficult modules.

### Changed (P10-B — failure reporting)
- Exhausted retryable Kite SDK failures now surface as `ProviderError` (with the
  original exception chained) instead of leaking SDK-specific exception types.
- MoSPI/OGD, Treasury and FRED responses with no valid observations are explicit
  partial-sync errors; empty or malformed payloads never become fabricated zeros.
- Ordinary per-symbol market-data failures retain the deliberate P3/P8 policy:
  skip + advance checkpoint + partial audit, so one bad symbol cannot wedge the
  universe. Authentication failures still abort at the last good prefix.

### Added (P10-A — scheduler, roadmap 10.3)
- FastAPI-lifecycle APScheduler `BackgroundScheduler` with five Asia/Kolkata
  jobs: daily Kite auth check, weekday EOD equity/index pulls with NSE holiday
  skips, daily macro/open-data sync and backup, and Sunday data-quality checks.
- DuckDB-only append-only `scheduled_job_runs` audit (migration 0006), including
  coalesced latest-occurrence boot catch-up, fresh-install suppression, failed
  run isolation, and per-job scheduled/manual locking. APScheduler deliberately
  retains its in-memory jobstore; no SQLAlchemyJobStore/SQLite store is added.
- Authenticated `GET /api/v1/jobs` status/history and
  `POST /api/v1/jobs/{job_id}/run` manual triggers (202/404/409), also mounted
  at the deprecated `/api` alias; scheduling can be disabled with
  `SCHEDULER_ENABLED=false` without hiding DuckDB history.
- Offline scheduler/API tests cover registration, a three-day outage, fresh
  installs, failures, holiday skips, bearer auth, and manual-run conflicts.

## [1.11.0] - 2026-10-12

### Added (P9 — scalability path, roadmap 9.1; documentation only, no code changes)
- New `docs/SCALING.md` records the four migration levers in trigger order:
  DuckDB → Postgres/TimescaleDB (via the `db.py:get_connection()` seam, with
  an honest dialect-audit list), APScheduler → arq/Dramatiq (jobs are already
  independent, checkpointed CLI modules), sidecar → standalone home-server
  service (the P5 `/api/v1` contract + bearer auth + `VITE_API_BASE` already
  support it; bind-host/TLS/token changes documented), and multi-user
  (provider Protocol + keyring namespacing + per-user data dirs).
- Non-goals stated explicitly: no horizontal scale for personal use; the
  `/api/v1` contract is the fixed compatibility boundary.

## [1.10.0] - 2026-10-12

### Added (P8-A — backend optimization, roadmap 8.1–8.3; measure-first)
- **8.1 Baseline benchmarks:** `scripts/bench_backend.py` seeds a
  deterministic synthetic DuckDB (~500 symbols × 1500 days) and measures
  single-symbol range reads, the latest-per-symbol scan, validated upsert
  throughput through the real write path, and parquet export time/size.
  Timing stays out of the pytest suite; before/after numbers are recorded
  in `docs/PERF.md`.
- **8.2 DuckDB tuning:**
  - Every `backend.db.get_connection()` now opens with a bounded thread
    count (`BAZZAR_DUCKDB_THREADS`, default `min(4, os.cpu_count())`) so the
    server's connection-per-request pattern cannot oversubscribe the host.
  - Validated upsert batches are written sorted by (symbol, exchange, date)
    for zone-map locality, and the write transport changed from row-at-a-time
    `executemany` to one set-based `INSERT ... SELECT ... ON CONFLICT` per
    batch over a pandas DataFrame — measured ~200x faster per batch with
    unchanged idempotent semantics (same PK, same ON CONFLICT update).
  - New `backend/history_export.py` (`python -m backend.history_export`):
    exports `daily_ohlcv` rows older than 5 years to hive-partitioned parquet
    under `<data>/parquet/daily_ohlcv/year=YYYY/` and creates the
    `daily_ohlcv_history` view over them. The table remains authoritative —
    no rows are deleted (future retention option documented in docs/PERF.md).
  - Trading-calendar validation now batch-loads the calendar slice for a
    bar batch in one query instead of one SQL round-trip per bar.
  - No explicit secondary index added: the primary-key ART index plus
    DuckDB's automatic zone maps already serve the measured read shapes in
    ~1 ms; rationale in docs/PERF.md.
- **8.3 Fetcher throughput:** `fetch_daily` runs a bounded (depth 4)
  producer/consumer prefetch — one daemon thread does the rate-limited
  network fetch of upcoming symbols while the main thread validates and
  upserts. Checkpoints still advance in strict symbol order over the
  contiguous completed prefix; per-symbol failure semantics (skip + advance
  + partial run) and auth-abort are unchanged; DuckDB is only ever written
  from the main thread. Quote-call audit: Kite quotes are already batched
  (one `quote(*keys)` call); the OpenAlgo REST API is per-symbol by design,
  so no batching was possible there.

### Added (P8-B — frontend optimization, roadmap 8.4; measure-first)
- **8.4 bundle baseline + code-split tabs:** baseline captured in
  `docs/PERF.md` (single 194.59 kB / 59.02 kB gzip JS chunk). Every
  top-level tab in `App.jsx` is now `React.lazy` behind one `<Suspense>`
  boundary with a themed black/gold "Loading…" fallback (`KiteStatus` stays
  eager in the topbar). The build emits one chunk per tab plus shared
  chunks; the entry chunk shrank to 151.68 kB / 49.27 kB gzip
  (-22.1% raw / -16.5% gzip).
- **Virtualized Indices table:** `@tanstack/react-virtual` renders only the
  visible window (overscan 10) once the visible row count reaches
  `VIRTUALIZE_THRESHOLD = 30` (fixed-height rows; `aria-hidden` spacer rows
  keep real table semantics; sticky header in a `max-h-[70vh]` scroll
  container). Below the threshold the table renders fully as before.
  Columns, styling and row-click chart behaviour are unchanged.
- **Memoized chart/risk cards:** `React.memo` on `ChartImage`, `RiskPanel`,
  `PortfolioRiskCard` and Indices table rows (primitive props / stable
  `useCallback` handlers), so the 60 s Home quote poll, Equity sub-tab
  switches and Indices filter keystrokes no longer re-render untouched
  chart/risk cards.
- **Frontend tests:** new vitest coverage for the virtualized table (window
  rendering + scroll updates in jsdom with mocked element sizes) and the
  lazy tab shell (login → Home through Suspense, tab switch to Indices).
  37 vitest tests total (was 32).
- Honest limitation (in `docs/PERF.md`): scroll fps / cold-start timings
  cannot be measured in the headless build environment; manual verification
  steps are documented there.

### Changed
- Version bumped to **1.10.0** (`package.json`, `pyproject.toml`).

## [1.9.0] - 2026-10-12

### Added (P7 — quant standardization + analytics endpoints, roadmap 7.1–7.3)
- **P7-A flagship standardization (7.1):** the ~20 flagship quant modules
  (`risk/`, `timeseries/`, `portfolio/`, `copulas/`, `stats/`) are
  import-pure (legacy demos moved verbatim under `if __name__ ==
  "__main__":`), carry module docstrings with the governing formula, and
  expose a `compute(...)` facade returning plain JSON-serializable dicts —
  per the P7 module standard in `quant/README.md`.
- **P7-B mass standardization (7.2):** the same standard applied to all
  remaining quant modules (187 total), gated by
  `tests/test_quant_import.py` (import purity + facade presence) on top of
  the pre-existing compile gate.
- **P7-C analytics service + API (7.3):** new `backend/analytics.py`
  service layer and `backend/analytics_routes.py`, mounted on `/api/v1`
  (+ deprecated `/api` alias), calling **only** the `quant/api.py` dispatch
  layer:
  - `GET /api/v1/analytics/var?symbol=&method=historical|parametric|montecarlo&confidence=`
    → VaR + ES of simple daily returns (positive loss fractions).
  - `GET /api/v1/analytics/volatility?symbol=&model=ewma|garch` → current
    conditional + annualized (252d) volatility.
  - `POST /api/v1/analytics/portfolio/risk` → normal-linear portfolio
    VaR/ES with Euler component-VaR split, annualized Sharpe/Sortino
    (zero risk-free rate, documented).
  - `GET /api/v1/analytics/backtest/var?symbol=&confidence=` → rolling
    one-day-ahead historical-simulation VaR backtest with Kupiec +
    Christoffersen decisions (5% significance) and the Basel zone
    (`green|amber|red`).
  - Never-fabricate guarantees: minimum-history floors (250 returns for
    VaR/portfolio, 60 for volatility, 250-day window + 30 days for the
    backtest) → `422 insufficient_data`; unknown method/model → 400 listing
    valid options; unknown symbol → 404. Every payload carries `asOf`,
    `source` and `cached`.
  - Results cached in the new DuckDB `analytics_cache` table (migration
    `0005_analytics_cache.sql`), keyed by endpoint + params + data
    fingerprint (latest bar date + row count) so a fresh ingest invalidates
    automatically; hits replay the payload with `cached: true`.
  - New tests: `tests/test_analytics.py` (service-level known-answer checks
    against `quant/api`, constructed-exception backtest) and
    `tests/test_analytics_api.py` (exact response shapes, envelope paths,
    cache-hit behaviour).

### Added (P7-D — risk analytics UI + release, roadmap 7.4)
- **Analytics API wrappers (7.4):** `src/api.js` gains `apiPost` (same
  bearer auth as `apiGet`) plus thin wrappers `getVar`, `getVolatility`,
  `getPortfolioRisk` and `getVarBacktest` over `/api/v1/analytics/*`.
  Non-2xx responses now throw `ApiError` carrying the HTTP status and the
  parsed `{error: {code, message}}` envelope, so the UI can render explicit
  states instead of generic failures.
- **Equity stock deep dive:** selecting a watchlist row (click) or any
  symbol via search opens a deep-dive card with the backend PNG chart and
  the new `src/components/RiskPanel.jsx` — VaR/ES (method selector
  historical/parametric/montecarlo, confidence 95%/99%), EWMA/GARCH
  volatility (current + annualized), and the VaR backtest summary
  (exceptions vs expected, Kupiec decision, green/amber/red Basel zone
  badge). Every block shows `as of {asOf}` + `n_obs` from its own payload;
  422 renders "Not enough history ({n_obs} obs, need {minimum})" and 404
  "Symbol not synced" — no fabricated numbers anywhere.
- **Home portfolio risk card:** `src/components/PortfolioRiskCard.jsx` —
  symbol + weight-percent inputs with a live sum-to-100 check, POSTs to
  `/api/v1/analytics/portfolio/risk`, and shows VaR/ES, portfolio
  volatility, undiversified VaR, annualized Sharpe/Sortino and the
  per-symbol Euler component-VaR split as theme-consistent bars, with the
  `asOf` stamp and the same explicit empty/error states.
- **Frontend tests:** new vitest coverage for the analytics wrappers
  (URL/method/body/auth, `ApiError` envelope propagation) and jsdom render
  tests for both new cards (empty states + data states, mocked fetch);
  `jsdom` added as a devDependency. 32 vitest tests total (was 20).

### Changed
- Version bumped to **1.9.0** (`package.json`, `pyproject.toml`).

## [1.8.0] - 2026-10-12

### Added (P6 — security pass, roadmap 6.1–6.5)
- **Secrets audit (6.1):** `.env.example` verified to document only
  non-secret values with empty placeholders, with comments pointing at the
  keyring CLI (`python -m backend.kite_auth set-secret`). New `.gitleaks.toml`
  (default rules + placeholder/doc allowlists) backing the existing gitleaks
  pre-commit hook; `detect-secrets` added to `requirements-dev.txt` as the
  pip-installable fallback with a committed `.secrets.baseline` (4 audited
  false positives: key-name constants + fake test keys). Both scans run over
  the working tree with **zero findings**. A combined CI workflow
  (gitleaks + pip-audit + npm audit) is staged at `docs/ci/security.yml` —
  copy into `.github/workflows/` to activate (`docs/ci/README.md`).
- **Dependency security (6.2):** new `make audit` target (pip-audit +
  `npm audit --audit-level=high`); `pip-audit` and `detect-secrets` added to
  dev requirements; Dependabot config staged at `docs/ci/dependabot.yml`
  (pip + npm + github-actions, weekly). zod is introduced at the patched
  `^4.6.7`. Remaining advisories (autobahn via kiteconnect's hard pin —
  unreachable WebSocket-ticker path; electron/electron-builder/vite/vitest
  dev-only tooling) are documented with justification in
  `SECURITY.md` → "Dependency audit exceptions".
- **Electron hardening (6.3):** `setPermissionRequestHandler` denies **all**
  renderer permission requests (and logs the attempt) plus a deny-all
  `setPermissionCheckHandler`; `will-navigate` now allowlists only the Vite
  dev origin in dev mode. New `electron/validation.cjs` holds zod schemas for
  every `ipcMain.handle` payload — `scraper:start`, `scraper:analyze`, and
  the https + host-allowlisted `shell:open-external` — with unit tests in
  `electron/__tests__/validation.test.js` (vitest). Already-present
  protections kept and verified: `contextIsolation`, `sandbox`, no
  `nodeIntegration`, explicit `webSecurity: true`, CSP, denied window-open,
  denied off-origin navigation.
- **Input & DB safety (6.4):** `backend/backup.py` no longer interpolates
  raw values into SQL — `EXPORT/IMPORT DATABASE` paths (parser-level
  literals that cannot take bind parameters) are escaped through the new
  `_sql_string_literal()`, and per-table row counts use the DuckDB relation
  API. `backend/sync_instruments.py`'s dynamic `NOT IN (...)` placeholder
  list is now pure bind parameters (paired `unnest(?::VARCHAR[])`).
  `backend/charts._sanitize_name()` additionally collapses all-dot results
  (`.`, `..`, `...`) so a sanitized name can never be a directory reference.
  New AST-based gate `tests/test_sql_safety.py` fails the suite on any
  f-string SQL with raw interpolation; `tests/test_path_traversal.py` pins
  traversal rejection (`../`, absolute paths, unicode lookalikes, NUL,
  percent-encoding) on the sanitizer, the cache store, and the chart
  endpoints.
- **Docs (6.5):** new `SECURITY.md` (threat model, token lifecycle, keyring
  story, dependency-audit process + exceptions, data-at-rest guidance,
  hardening checklist). SPEC.md gains binding security rules (DB safety, IPC
  validation, secrets inventory, audit gate); README's Security section
  points at both.

## [1.7.0] - 2026-10-12

### Added (P5 — backend API hardening, roadmap 5.1–5.5)
- **Localhost bearer-token handshake (5.1):** the Electron main process
  generates a random 32-byte hex token per launch (`crypto.randomBytes`),
  passes it to the FastAPI sidecar via `BAZZAR_API_TOKEN`, and exposes it to
  the renderer over a new `get-api-token` IPC (`window.bazzar.getApiToken()`
  in `preload.cjs`). `src/api.js` attaches `Authorization: Bearer <token>` to
  every request. A new `BearerAuthMiddleware` returns 401 (in the standard
  error envelope) for any `/api/*` request without the matching token when
  the env var is set; unset = documented open dev fallback. Sole exemption:
  `/api/auth/kite/callback` (+ `/api/v1` twin) — the external browser is
  redirected there by kite.trade after login and cannot know the token; the
  one-time `request_token` is itself the credential.
- **CORS lockdown (5.2):** `allow_origins` is exactly the Vite dev origins
  plus `"null"` (packaged Electron `file://` pages send `Origin: null`);
  methods narrowed to GET/POST, headers to Authorization/Content-Type/
  If-None-Match. The server binds `127.0.0.1` only (unchanged, now
  documented).
- **Contract hardening (5.3):** single error envelope
  `{"error": {"code", "message"}}` via global exception handlers
  (HTTPException → snake_case status code, validation → 422
  `validation_error`, catch-all → 500 `internal_error` with server-side
  traceback logging, never leaking internals). Every request gets an
  `X-Request-ID` (uuid4, bound to structlog context). All routes now live
  under `/api/v1`; the flat `/api` mount stays as a deprecated alias for one
  release (excluded from the OpenAPI schema) and the renderer calls
  `/api/v1`. New `backend/schemas.py` holds pydantic response models wired
  as `response_model=` on the main GET endpoints (indices, home/indices,
  macro, benchmarks, search, quotes, kite auth, health/ready/health-data).
- **Performance (5.4):** `GZipMiddleware` (1KB minimum); weak body-hash
  ETags with `If-None-Match` → 304 on `/api/indices`, `/api/macro*` and
  `/api/benchmarks*`; chart PNGs are now cache-first with a data-fingerprint
  manifest under `<data dir>/cache/charts/<kind>/<key>_<paramhash>.png` +
  `manifest.json` (unchanged data → cache hit, fresh sync → re-render, the
  matplotlib generation path itself unchanged); chart rendering is capped by
  an `asyncio.Semaphore` (`BAZZAR_API_CONCURRENCY`, default 4) and moved off
  the event loop via `run_in_threadpool`.
- **Readiness & graceful shutdown (5.5):** `/api/health` stays liveness;
  new `/api/health/ready` checks DuckDB opens, migrations are at latest and
  the data dir is writable → 200 `{"status": "ready", ...}` else 503
  envelope. The sidecar logs a clean shutdown event on SIGTERM/SIGINT;
  Electron now SIGTERMs the sidecar on quit and SIGKILLs it after a 3s
  grace period.
- **Renderer:** chart `<img>` consumers fetch PNGs as authenticated blobs
  through `fetchChartObjectUrl()` (object URLs, revoked on cleanup) inside
  `ChartImage.jsx`; `KiteStatus.jsx` now goes through `apiGet` like every
  other component. `index.html` CSP `img-src` gains `blob:` for the object
  URLs.

### Tests (P5)
- New suites: `test_api_auth.py` (401/200 matrix + dev fallback + callback
  exemption), `test_api_contracts.py` (envelope shapes on 401/404/422/500,
  X-Request-ID, v1/alias equivalence, CORS allow/deny, exact response-shape
  keys), `test_api_perf.py` (ETag 200→304, gzip, warm indices p95 timing),
  `test_health_ready.py` (liveness vs readiness incl. unwritable data dir),
  `test_chart_cache.py` (manifest caching, fingerprint invalidation, per-
  param cache keys); vitest coverage for the bearer header + chart blob
  fetching in `src/__tests__/api.test.js`.

## [1.6.0] - 2026-10-12

### Added (P4-A — government / open-data source fetchers)
- **RBI DBIE source** (`backend/sources/rbi.py`): fetches Indian benchmark
  series from the RBI Database on Indian Economy gateway
  (`POST https://data.rbi.org.in/CIMS_Gateway_DBIE/GATEWAY/SERVICES/<service>`,
  guest bearer via `security_generateSessionToken`, HTML-entity-encoded JSON
  responses). G-Sec 10Y/5Y yields (`YIELD_GOV_SEC_RN`, sliced by residual
  maturity) and 91-day T-Bill yield (`YIELD_TB_RN`, 15–91 days) into
  `benchmark_observations`; weekly forex reserves (`FR_EXG_RESV_RN`, total,
  US$ million → USD bn) into `macro_observations`. Series codes, dimensions
  and parameters live in `db_config.json -> sources.rbi` (no magic IDs in
  code). Policy rates (repo / reverse repo / CRR / `rbi_repo`) are config-
  ready but skipped with a log line: DBIE carries them only in the
  "Key Rates" indicators report (id 531) behind the BOE OpenDocument
  guest-token chain — a documented P4 follow-up, never fabricated.
- **International benchmarks** (`backend/sources/intl.py`): US Treasury
  daily par yield curve CSV (tolerant of the legacy `10 Yr` and current
  `BC_10YEAR` column names) → `us_10y`; FRED `FEDFUNDS` → `us_fed_funds`
  (skipped with a clear log line when `FRED_API_KEY` is unset).
- **Benchmark upsert helper** (`backend/benchmarks.py`):
  `upsert_benchmark_observation` — idempotent ON CONFLICT upsert with
  series-key validation against `benchmark_series` (mirrors
  `backend.macro.upsert_observation`).
- Both syncs run inside `ingestion_run` (`rbi_macro` / `intl_benchmarks`)
  with per-series failure → partial status; HTTP via injectable sessions,
  TokenBucket rate limiting and tenacity backoff on 429/5xx.
- Settings: `fred_api_key` (FRED_API_KEY) and `ogd_api_key` (OGD_API_KEY,
  reserved for P4-B) — non-secret public keys, .env only (see .env.example).

### Added (P4-B — MoSPI/OGD + NSE open-data fetchers)
- **MoSPI via data.gov.in OGD** (`backend/sources/mospi.py`, roadmap 4.2):
  `GET https://api.data.gov.in/resource/{resource_id}?api-key={OGD_API_KEY}`
  for `cpi_inflation` (monthly) and `wpi_inflation` (monthly) into
  `macro_observations`. Resource IDs, field mappings and period formats
  live in `db_config.json -> sources.ogd.resources` (no magic IDs in code);
  the whole sync is skipped cleanly when `OGD_API_KEY` is unset, and
  `iip`/`gdp_growth` ship with empty resource IDs plus documented gap
  notes (no live OGD series — skipped with a log line, never fabricated).
  Tolerant pure period parser: "Jan 2025", "2025-01", "01/2025",
  "Q1 2024-25" → monthly `YYYY-MM` / quarterly `YYYY-Qn` labels.
- **NSE open data** (`backend/sources/nse_open.py`, roadmap 4.3): market
  holidays from `api/holiday-master?type=trading` upserted into
  `trading_calendar` via the new `backend.calendar.upsert_trading_days`
  helper (Muhurat special sessions stay trading days, matching the seeded
  calendar); FII/DII daily flows from `api/fiidiiTradeReact` into the new
  `fii_dii` benchmark group (`fii_net` / `dii_net`, ₹ crore); index
  constituents from `api/equity-stockIndices` cached under
  `BAZZAR_DATA_DIR/cache/nse/` (6h TTL, stale-cache fallback, `[]` on
  failure — a data-access helper for future UI, no DB table). Cookie
  bootstrap against `www.nseindia.com` with one 401/403 re-auth retry,
  TokenBucket + tenacity on 429/5xx.
- Both syncs run inside `ingestion_run` (`mospi_macro` / `nse_open`) with
  per-series/per-dataset failure → partial status; tests run fully offline
  on sanitized recorded fixtures (OGD monthly/quarterly payloads,
  holiday-master, fiidiiTradeReact, equity-stockIndices).

### Added (P4-C — reconciliation & data quality, roadmap 4.5)
- **`data_quality` table** (migration `0004_data_quality.sql`): append-only
  audit of every check result — `(check_name, target, period, severity
  ('info'|'warn'|'fail'), message, details JSON, created_at)`. Owned by
  migrations (sequence + default), same pattern as the P2 ops tables.
- **Reconciliation checks** (`backend/reconcile.py`):
  `check_kite_vs_bhavcopy` samples up to 10 stored NSE closes from the
  latest stored trading day and compares them against the official NSE
  bhavcopy (provider injectable; >0.5% diff → warn, >2× → fail, missing
  either side → info "no data to compare"); `check_macro_freshness` flags
  stale `macro_observations` per the series' configured `frequency`
  (tolerances are documented constants; never-synced → info);
  `check_benchmark_freshness` does the same for `benchmark_observations`
  per group cadence (daily groups ~7d, monthly `repo_rates` 45d).
  `run_all` executes every check inside an `ingestion_run(con,
  "reconcile")` (fail-severity findings → partial run) and returns a
  `{checks_run, info, warn, fail, status}` summary. CLI:
  `python3 -m backend.reconcile` (exit 1 on any fail-severity finding).
- **One-command seed CLI** (`backend/sources/sync_all.py`):
  `python3 -m backend.sources.sync_all` runs RBI → intl benchmarks (FRED
  skipped without a key) → MoSPI/OGD (skipped without a key) → NSE open →
  `reconcile.run_all`, prints a per-source status table plus the
  data-quality summary, and exits 1 only on hard failures — missing keys /
  offline sources are clean skips, never crashes.
- **`GET /api/health/data`**: `{status, checks, summary, asOf}` — latest
  `data_quality` row per (check_name, target); `red` when an unresolved
  fail is younger than 48h, `amber` on any current warn or older unresolved
  fail, else `green`; empty table → green with empty checks (never a 500).
- **Tests**: 30 new tests — reconcile checks with a fake bhavcopy provider,
  macro/benchmark freshness per frequency, run_all audit + CLI exit codes,
  sync_all offline fail-soft behaviour, and the health endpoint matrix
  (empty/warn/recent-fail/old-fail/resolved).

## [1.5.0] - 2026-09-07

### Added (P3 — Kite Connect integration)
- **Provider abstraction** (`backend/providers/`): a `MarketDataProvider`
  protocol (daily history, quotes, instrument master) with explicit
  `ProviderError` / `ProviderAuthRequired` / `ProviderCapabilityError`
  semantics. Fetchers are provider-agnostic; tests inject fakes.
- **Kite Connect provider** (`providers/kite.py`): primary market-data
  source. Daily-only (`interval="day"` hardcoded), historical windows chunked
  at ≤ 2000 days per call (a 10-year backfill is 2 chunks/symbol), ~2.5
  requests/second token bucket with jitter, tenacity exponential backoff on
  429/5xx/network errors, and `TokenException` → `KiteAuthRequired` with NO
  retry-loop (Kite tokens expire daily — re-authentication is a user action).
- **Kite auth flow** (`backend/kite_auth.py` + 4 API endpoints): redirect
  login (`GET /api/auth/kite/login-url`), exchange callback
  (`GET /api/auth/kite/callback`), status (`GET /api/auth/kite/status`),
  disconnect (`POST /api/auth/kite/disconnect`). The access token and
  `KITE_API_SECRET` live in the **OS keyring only** — never .env/DB/git;
  `.env` holds only the non-secret `KITE_API_KEY`. CLI:
  `python -m backend.kite_auth set-secret|status|logout`.
- **Instrument-master sync** (`backend/sync_instruments.py` + migration
  `0003_kite_instruments.sql`): `securities` gains `instrument_token`,
  `lot_size`, `tick_size`; sync upserts the NSE/BSE master (index segment →
  `*_INDEX` exchanges), deactivates — never deletes — vanished listings, and
  refuses to deactivate anything on an empty dump. Audited via
  `ingestion_runs` (job `instrument_sync`).
- **NSE bhavcopy fallback provider** (`providers/nse_bhavcopy.py`): official
  NSE archive CSVs, polite headers, backoff on 429/5xx, 404 = holiday.
  EOD-only (no quotes/instruments — raises `ProviderCapabilityError`).
- **Renderer**: `KiteStatus` pill in the topbar (polls status every 30s;
  "Connect Kite" opens the login URL in the system browser via a new
  allowlisted `shell:open-external` IPC — https + kite.trade hosts only).
- **Tests**: 41 new tests — provider protocol, chunking, retry/auth mapping,
  keyring auth store, auth endpoints, instrument sync, provider-flag fetch
  semantics (partial vs failed runs), bhavcopy parsing.

### Changed
- `fetch_daily` / `fetch_indices` accept `--provider {kite,openalgo,nse_bhavcopy}`
  (default: `MARKET_DATA_PROVIDER` setting, `openalgo`). Per-symbol failures
  skip the symbol, advance the checkpoint, and finish the run as **partial**
  (new `ingestion_runs` status); auth failures abort with exit code 3.
- `backend/openalgo_client.py` is now a compatibility shim re-exporting from
  `backend/providers/openalgo.py`.

## [1.4.0] - 2026-09-07

### Added (P2 — data layer hardening)
- **Schema versioning**: `schema_migrations` table + `backend/migrate.py`
  runner applying `backend/migrations/NNNN_*.sql` in order inside
  transactions. `0001_init.sql` = generated baseline of the config domain
  tables; `0002_ops_tables.sql` = operational tables. `initialize_database()`
  is now "migrate to latest → config sync → seed".
- **Write-path validation** (`backend/validation.py`): every OHLCV upsert is
  validated (positive prices, `high >= low`, `low <= open/close <= high`,
  `volume >= 0`, no future dates, no duplicate batch keys, trading-calendar
  alignment inside the seeded coverage window). Invalid rows are quarantined
  into `data_rejects` with job/table/payload/reason — never silently dropped,
  never crashing a run.
- **Trading calendar** (`backend/calendar.py` + `backend/data/nse_calendar.csv`):
  NSE calendar seeded for 2025–2026 (holidays from NSE circulars 170/2024 and
  172/2025 + 03/2026; Union Budget Saturday 2025-02-01 and Muhurat sessions
  2025-10-21 / 2026-11-08 marked as trading days). `is_trading_day` returns
  `None` outside coverage so historical data is never rejected on a guess.
- **Ingestion audit** (`backend/ingestion.py`): `ingestion_runs` records every
  fetch job (started/finished, rows written/rejected, status, error);
  `data_freshness()` reports per-job `data_as_of` for staleness badges.
- **Backups** (`backend/backup.py`): `python -m backend.backup create` exports
  timestamped parquet snapshots to `data/backups/` with retention (14 daily +
  12 monthly); `restore` imports a snapshot into a fresh database file.
- **API**: `GET /api/meta/ingestion` (freshness + recent runs) and
  `GET /api/meta/rejects` (quarantine inspection).
- **Tests**: 49 new tests — migrations idempotency, validation rules,
  calendar semantics, ingestion audit, checkpoint resume, and a
  backup→restore round-trip asserting byte-identical per-table row counts.

### Changed
- `fetch_daily` / `fetch_indices` write through the validated upsert path and
  run inside an `ingestion_run` audit wrapper; checkpoint discipline
  unchanged (strict alphabetical, resume-after-checkpoint).

## [1.3.0] - 2026-09-07

### Changed (P0 — repository hygiene)
- Reorganized the 180 loose root-level Python quant modules into the `quant/`
  package with six domain subpackages: `risk`, `copulas`, `timeseries`,
  `portfolio`, `stats`, `pricing`. No logic changes.
- Moved original root-level React components to `archive/frontend-legacy/`
  (the repaired, supported versions live in `src/components/`).
- Moved the Go/Fyne scraper prototype (`main.go`, `commodity_scarp.go`,
  `go.mod`) to `archive/go-scraper/`; it remains source-only reference.
- Renamed `John_Techincal.py` → `quant/timeseries/john_technical.py` (typo).
- Renamed `copula_monte_carloo_var.py` →
  `quant/copulas/copula_monte_carlo_t_marginals.py` (typo; distinct module,
  not a duplicate).
- Moved `ChartDashboard.py` (early draft of `FundamentalAnalyzer`) to
  `archive/frontend-legacy/`.
- Removed the stray 1-byte `quant` placeholder file.

### Added (P1 — engineering foundation)
- `pyproject.toml` with project metadata, ruff (lint+format), mypy, and
  pytest configuration.
- `requirements-dev.txt` (pytest, ruff, mypy, pre-commit, …) and expanded
  runtime `requirements.txt` (pydantic, pydantic-settings, structlog,
  tenacity).
- Pre-commit hooks: ruff, ruff-format, trailing whitespace, YAML check,
  gitleaks (secret scanning).
- GitHub Actions CI (`.github/workflows/ci.yml`): Python gate
  (ruff, ruff format, mypy, pytest) + Node gate (eslint, prettier check,
  vitest, vite build) + gitleaks scan.
- Dependabot for pip, npm, and GitHub Actions.
- `backend/settings.py` — single validated configuration object
  (pydantic-settings), fails fast on bad config.
- `backend/logging_config.py` — structured JSON logging (structlog),
  rotating file under `data/logs/`.
- ESLint 9 flat config + Prettier + Vitest for the JS side; `npm run check`
  runs the full JS gate.
- `tests/` — compile gate for every module in `quant/` and `backend/`,
  backend import smoke test.
- `Makefile` with `make check` / `make setup` / `make dev` entry points.
- `ARCHITECTURE.md`, this changelog, and `archive/README.md`.

[1.3.0]: https://github.com/Tech-ka-14/bazzar/compare/v1.2.0...v1.3.0
