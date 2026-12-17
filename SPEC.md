# Bazzar Desktop Installer Specification

## Product definition
The repository is a flat collection of React financial-terminal components, two Go/Fyne scraper prototypes, and 180 standalone Python quant modules. It has no runnable top-level application or dependency manifests. For installation purposes, the shippable product is defined as **Bazzar Terminal**, a Windows desktop application built from the React financial-terminal UI.

## Runtime architecture
- **Desktop shell:** Electron (`electron/main.cjs`) opens the production renderer from `dist/index.html` and exposes only a narrow, context-isolated preload API.
- **Renderer:** Vite + React + Tailwind CSS. Existing repository components are moved under `src/components/` and repaired with explicit imports/exports.
- **Bundled repository payload:** Every original source file (Python, Go, JSX, docs, manifests) is included under the installed app's `resources/repository/` directory via electron-builder `extraResources`.
- **Python payload:** `requirements.txt` captures the Python modules' third-party dependencies. The desktop app does not silently execute 180 unrelated scripts; the installer ships them as source resources for audit/development use.
- **Go payload:** `go.mod` documents the scraper dependencies. The scraper remains source-only because `main.go` still points to a placeholder URL.

## Scraper test-bench contract
- Add a dedicated **Scraper** tab to the desktop navigation.
- The original Go/Fyne scraper remains source-only because it is not wired to the Electron app and still contains placeholder selectors/URLs.
- Implement a safe Electron-main scraper service for product testing:
  - Offline sample-data mode must work without network access.
  - Optional URL mode may fetch a CSV/JSON document through the main process.
  - Scraped rows must be written to a CSV under Electron `app.getPath('userData')`.
  - Start, pause/resume where practical, cancel, and analyze actions must be exposed through a narrow context-isolated IPC API.
- Analysis must report row count, unique symbols, date range, average/min/max close, total volume, and top absolute close-to-open movers.
- The Scraper tab must show status, progress, output path, analysis cards, and a data preview.

## Update-notification contract
- Add an update banner in the renderer and an Electron-main update check.
- Version checks must compare the running app version to a packaged update manifest; an optional remote manifest URL may be supplied with `BAZZAR_UPDATE_MANIFEST_URL`.
- The manifest must support `enabled`, `latestVersion`, `message`, `url`, and `publishedAt`.
- Version 1.1.0 ships with the notification toggled on so installed 1.1.0 instances display the available-update banner.
- This is a notification mechanism, not a full auto-updater.

## Installer contract
- Build output: Windows NSIS installer (`Bazzar Terminal Setup <version>.exe`).
- Default install location: per-user Windows app directory managed by electron-builder.
- Create desktop and Start Menu shortcuts.
- Allow the user to choose the installation directory.
- Include the complete original repository payload and generated dependency manifests.
- No network access is required after installation for the desktop shell to launch.

## Verification contract
- `npm ci` must succeed.
- `npm run build` must produce `dist/`.
- `npm run dist:win:nsis` must produce a `.exe` NSIS installer under `release/` without requiring wine; `npm run dist:win` remains the standard electron-builder path for Windows/wine-capable builders.
- Packaging file lists must be inspected to confirm the repository payload is present.

---

# Bazzar Data Platform Specification (v1.2.0)

Binding contract for the OpenAlgo/DuckDB data layer, the local Python chart
renderer, and the renderer UI rework. All modules MUST implement to these
interfaces exactly.

## Architecture
- **DuckDB** is the only data store. `backend/db_config.json` is the single
  database setup configuration file: it defines every table, the full index
  universe, the macro indicator registry, and the fetch policy. The entire
  database is created from — and only from — this file.
- **Market data source:** OpenAlgo REST API with the Motilal Oswal broker
  (https://github.com/marketcalls/openalgo-docs/blob/main/connect-brokers/brokers/motilal-oswal.md).
  Per those docs: `BROKER_API_KEY` = Motilal client code, `BROKER_API_SECRET`
  = generated API key, plus the OpenAlgo host `OPENALGO_API_KEY` and
  `OPENALGO_BASE_URL` (default `http://127.0.0.1:5000`).
- **Credentials never enter git.** They live in `.env` (gitignored). Only
  `.env.example` with empty placeholders is committed.
- **Rate-limit policy:** daily timeframe (`interval: "D"`) only. No
  intraday/smaller timeframe is ever requested. Symbols are processed in
  strict alphabetical order; a `fetch_checkpoint` table records the last
  completed symbol so an interrupted pull resumes at the next symbol.
- **Charts:** TradingView / lightweight-charts is fully removed. Charts are
  built locally in Python with matplotlib (Agg backend), dark terminal theme,
  rendered to PNG and served over the local API.
- **Data dir:** `BAZZAR_DATA_DIR` (default `./data`, gitignored) holds
  `bazzar.duckdb` and the chart cache.

## Python package `backend/`
- `db_config.json` — config file (tables, indices universe incl. every index
  listed in the instructions, macro registry w/ source+url, fetch policy).
- `db.py` — `get_connection()`, `initialize_database(config_path)` creating
  tables: `securities`, `daily_ohlcv`, `index_daily`, `index_master`,
  `macro_series`, `macro_observations`, `benchmark_series`,
  `benchmark_observations`, `fetch_checkpoint`.
- `openalgo_client.py` — compatibility shim re-exporting from
  `providers/openalgo.py` (kept for existing imports).
- `providers/` — market-data provider abstraction (P3): `base.py`
  (`MarketDataProvider` protocol, `Bar`/`Instrument`/`Quote` types,
  `ProviderError`/`ProviderAuthRequired`/`ProviderCapabilityError`),
  `ratelimit.py` (shared token bucket), `kite.py` (Zerodha Kite Connect —
  primary), `openalgo.py` (fallback), `nse_bhavcopy.py` (free EOD fallback),
  `__init__.py` (registry + `get_provider()` factory + `load_token_map()`).
- `kite_auth.py` — Kite session store in the OS keyring ONLY (access token +
  API secret never touch .env/DB/git); CLI `set-secret|status|logout`.
- `sync_instruments.py` — Kite instrument master → `securities` upsert
  (instrument_token/lot_size/tick_size; index segment → `*_INDEX` exchanges;
  vanished listings deactivated, never deleted).
- `fetch_daily.py` — alphabetical daily OHLCV pull with checkpoint resume;
  `--provider` flag (P3), per-symbol failures → partial run. P8-A: a bounded
  producer/consumer prefetch overlaps the next symbol's network fetch with
  the current symbol's validation+upsert; checkpoints still advance in
  strict symbol order over the contiguous completed prefix, auth failure
  aborts, single DuckDB writer (main thread).
- `fetch_indices.py` — daily OHLC + 52-week high/low for every index in
  `index_master`; same `--provider` semantics.
- `history_export.py` — P8-A derived export: `daily_ohlcv` rows older than
  5 years are written to hive-partitioned parquet
  (`<data>/parquet/daily_ohlcv/year=YYYY/`) and exposed as the
  `daily_ohlcv_history` view; the table stays authoritative (no deletion).
- Write-path convention (P8-A): validated upsert batches are written sorted
  by primary key ((symbol, exchange, date)) via one set-based
  `INSERT ... SELECT ... ON CONFLICT` per batch; every DuckDB connection is
  opened with a bounded thread count (`BAZZAR_DUCKDB_THREADS`, default
  `min(4, cpu_count)`).
- `macro.py` — macro indicator registry loader + observation import helpers.
- `reconcile.py` — data-quality checks (P4-C): kite-vs-bhavcopy close
  reconciliation, macro/benchmark freshness vs configured cadence; results
  are appended to the `data_quality` table inside an `ingestion_run` audit
  context. CLI `python3 -m backend.reconcile` (exit 1 on fail-severity).
- `sources/` — government/open-data fetchers (P4): `rbi.py`, `intl.py`,
  `mospi.py`, `nse_open.py`, plus `sync_all.py` (one-command seed:
  all sources + reconcile; missing keys/offline = clean skips, exit 1 only
  on hard failures).
- `scheduler.py` — P10-A APScheduler `BackgroundScheduler`, started/stopped
  with the FastAPI lifecycle (`SCHEDULER_ENABLED=true` by default; forced off
  in tests). Asia/Kolkata cron jobs: Kite auth check 08:00 daily, EOD equity +
  index pull 18:30 Mon–Fri (known NSE holidays skipped with an audit note),
  macro sync 19:00 daily, backup 19:30 daily, data-quality Sunday 20:00. Jobs
  call the same entry points as their CLIs; exceptions become `failed` audit
  rows + logs and never terminate dispatch. A non-blocking per-job lock covers
  scheduled and manual executions. Every job/audit uses its own
  `get_connection()` and closes it; no DuckDB connection crosses threads.
  Persistence is deliberately DuckDB-only: APScheduler uses its in-memory
  jobstore, **not SQLAlchemyJobStore/SQLite**, and append-only
  `scheduled_job_runs` is the execution history. At boot, each job with prior
  scheduled history compares its latest `scheduled_for` to its cron and runs
  only the latest overdue occurrence once (`missed-catchup`); fresh installs
  and jobs with no scheduled history never catch up. Manual runs have null
  `scheduled_for` and do not affect catch-up. Ordinary future cron runs resume
  immediately after the coalesced catch-up.
- `charts.py` — matplotlib candlestick/line PNG renderers + the cache-first
  chart store (`<data dir>/cache/charts/...` + `manifest.json`, keyed by data
  fingerprint) (P5).
- `middleware.py` — `RequestIDMiddleware` (X-Request-ID + structlog binding),
  `BearerAuthMiddleware` (P5 token gate), `WeakETagMiddleware` (304s on the
  slow-changing GETs), and the shared `error_envelope()` shape (P5).
- `schemas.py` — pydantic response models wired as `response_model=` on the
  main GET endpoints; this file *is* the machine-checked API contract (P5).
- `server.py` — FastAPI app (uvicorn, port `BAZZAR_API_PORT`, default 8787,
  loopback-only bind to `127.0.0.1`).

## Local HTTP API contract (base `http://127.0.0.1:8787`)

Versioning & envelope (P5, roadmap 5.1–5.3):
- All routes are mounted under `/api/v1`; the flat `/api` mount remains as a
  **deprecated** alias for one release (identical responses, excluded from
  the OpenAPI schema). The renderer calls `/api/v1` only.
- **Auth:** when `BAZZAR_API_TOKEN` is set (the Electron shell generates a
  random 32-byte hex token per launch and passes it to the sidecar), every
  `/api/*` request must carry `Authorization: Bearer <token>` — else 401.
  When the variable is unset (plain `python -m backend.server` dev run) the
  API is open: a documented development fallback. Sole exemption:
  `GET /api/auth/kite/callback` (the external-browser Kite redirect cannot
  know the token; its one-time `request_token` is the credential).
- **Error envelope:** every non-2xx JSON error is
  `{"error": {"code": "<snake_case>", "message": "<human readable>"}}` —
  HTTPException → snake_case of its status phrase, request validation →
  `422 validation_error`, anything unexpected → `500 internal_error`
  (traceback logged server-side with the request id, never leaked).
- Every response carries an `X-Request-ID` header (uuid4; an incoming
  `X-Request-ID` is echoed) bound to the server log lines.
- CORS allows exactly `http://localhost:5173`, `http://127.0.0.1:5173` and
  `"null"` (packaged Electron `file://` pages send `Origin: null`); methods
  GET/POST, headers Authorization/Content-Type/If-None-Match.
- Health trio: `GET /api/health` is **liveness** (always 200
  `{ok, db, version}` when the process serves); `GET /api/health/ready` is
  **readiness** (DuckDB opens + migrations at latest + data dir writable →
  200 `{status: "ready", db, version}`, else 503 envelope);
  `GET /api/health/data` is the data-quality report below.

Endpoints (paths shown under the deprecated alias; prepend `/v1` for the
canonical mount):
- `GET /api/health` → `{ok, db, version}` (liveness)
- `GET /api/health/ready` → `{status, db, version}` (readiness; 503 envelope
  when the data dir is unwritable, DuckDB fails, or migrations are pending)
- `GET /api/health/data` → `{status, checks, summary, asOf}` — data-quality
  status from `data_quality` (P4-C): latest row per (check_name, target);
  `red` on an unresolved fail younger than 48h, `amber` on any current warn
  or older unresolved fail, else `green`; empty table → green, never 500
- `GET /api/jobs` → `[{id, name, next_run, last_run: {status, started_at,
  finished_at, detail}|null}]`; also works with scheduling disabled
  (`next_run = null`), with `last_run` read from DuckDB
- `POST /api/jobs/{job_id}/run` → 202 `{status: "triggered", job_id}` and an
  asynchronous manual run; unknown ids → 404 envelope, a job already running
  → 409 envelope. Both jobs routes use the standard bearer auth
- `GET /api/system/status` → `{db_size_bytes, db_path_redacted, jobs,
  data_freshness, provider, scheduler_enabled, asOf}`. The redacted path is
  only the DuckDB file name; `jobs` reuses the jobs projection above;
  `data_freshness` contains only non-empty stores as `{table, latest_date,
  latest_period, rows}` (exactly one latest field is populated), and `provider`
  is `{name, kite}` with the non-secret Kite auth status. Empty/new databases
  return empty freshness and null job history, never a 500.
- `GET /api/system/diagnostics` → authenticated `application/zip` attachment
  named `bazzar-diagnostics-<UTC timestamp>.zip`. It contains `status.json`,
  `health.json` (liveness/readiness/data), `schema_migrations.json`, the last
  100 `scheduled_job_runs` and `data_quality` rows, and at most the last 2,000
  lines/1 MB from each bounded `bazzar.log` rotation. Credential assignments,
  configured tokens and exact Kite keyring values are redacted recursively;
  `.env`, keyring exports and the DuckDB file itself are never bundled.
- `GET /api/home/indices` → `[{name, symbol, value, change, changePct, asOf}]`
  (value = current/last close, change = pointwise change, changePct = %)
- `GET /api/indices` → `[{symbol, name, exchange, open, high, low, close,
  yearHigh, yearLow, asOf}]` for the full index universe
- `GET /api/indices/{symbol}/chart.png` → PNG candlestick chart (daily)
- `GET /api/stocks/{symbol}/chart.png?exchange=NSE` → PNG candlestick chart
- `GET /api/search?q=<text>&limit=10` → `[{symbol, name, exchange}]` using the
  dictionary method: case-insensitive prefix matches first, then substring,
  then token matches, ranked, over the `securities` dictionary
- `GET /api/quotes?symbols=A,B` → `{symbols: {A: {value, change, changePct, asOf}|null}}`
- `GET /api/benchmarks` → `{groups: [{key, title, unit, series: [{name,
  latest, change, asOf}]}]}` with keys `rbi_gsec`, `us_treasury_10y`, `sgb`,
  `repo_rates` (RBI repo vs US Fed funds)
- `GET /api/benchmarks/{key}/chart.png` → PNG line chart
- `GET /api/macro` → `[{key, title, category, unit, frequency, source,
  sourceUrl, latest, period, change}]` for the whole macro registry
- `GET /api/auth/kite/login-url` → `{url}` for the Zerodha redirect login
  (503 when `KITE_API_KEY` is not configured)
- `GET /api/auth/kite/callback?request_token=...` → exchanges the token for a
  session stored in the OS keyring → `{status: "connected", user_id, user_name}`
- `GET /api/auth/kite/status` → non-secret auth state `{configured,
  api_key_set, authenticated, user, login_time, expires_hint}` — never tokens
- `POST /api/auth/kite/disconnect` → clears the session (keeps the API secret)
- `GET /api/analytics/var?symbol=INFY&method=historical|parametric|montecarlo&confidence=0.99`
  → `{symbol, method, confidence, var_pct, var_value, es_pct, n_obs, asOf,
  source, cached}` — VaR + ES of the symbol's simple daily returns as
  positive loss fractions (P7-C); `var_value` is null (no position size is
  tracked — never fabricated)
- `GET /api/analytics/volatility?symbol=INFY&model=ewma|garch` → `{symbol,
  model, current_vol, annualized_vol, params, n_obs, asOf, source, cached}`
  — current conditional daily volatility + annualized (252 trading days)
- `POST /api/analytics/portfolio/risk` body `{"weights": {"INFY": 0.6,
  "TCS": 0.4}, "confidence": 0.99}` → `{symbols, weights, confidence,
  var_pct, es_pct, portfolio_volatility, undiversified_var, component_var,
  sharpe, sortino, n_obs, asOf, source, cached}` — normal-linear portfolio
  VaR/ES with the Euler component split; legs aligned on common dates,
  `asOf` = latest date common to every leg; Sharpe/Sortino annualized from
  daily portfolio returns at a zero risk-free rate
- `GET /api/analytics/backtest/var?symbol=INFY&confidence=0.99` → `{symbol,
  method, confidence, window, n_obs, exceptions, exception_rate,
  expected_exceptions, kupiec: {lr, p_value, decision}, christoffersen,
  basel_zone, asOf, source, cached}` — rolling one-day-ahead
  historical-simulation VaR backtest; decisions at 5% significance;
  `basel_zone` ∈ `green|amber|red`
- Analytics failure modes (P7-C, never fabricate): unknown method/model →
  400 `bad_request` listing the valid options; unknown symbol → 404
  `not_found`; insufficient history → 422 `insufficient_data` (minimums:
  250 returns for VaR/portfolio, 60 for volatility, 250-day estimation
  window + ≥30 backtest days for the backtest). Results are cached in the
  DuckDB `analytics_cache` table keyed by (endpoint, params, data
  fingerprint = latest bar date + row count); a cache hit replays the
  payload with `cached: true`, and every payload carries `asOf` + `source`.
- All list endpoints return `null`/`[]` fields (never fabricated numbers)
  when data has not been synced yet; the UI shows an "awaiting data sync"
  state.

## Renderer contract (`src/`)
- API base: `import.meta.env.VITE_API_BASE || 'http://127.0.0.1:8787'`,
  centralised in `src/api.js` (tiny fetch wrapper + `chartUrl()` helpers).
- Auth (P5): the renderer obtains the per-launch bearer token from
  `window.bazzar.getApiToken()` (Electron preload → main-process IPC) and
  `src/api.js` sends it as `Authorization: Bearer <token>` on every request.
  Chart PNGs cannot carry headers in an `<img>` tag, so `ChartImage.jsx`
  fetches them as authenticated blobs (`fetchChartObjectUrl`) and renders
  object URLs (revoked on cleanup); CSP `img-src` therefore includes
  `blob:`. All paths are the versioned `/api/v1/...`.
- `src/components/SearchInput.jsx` — reusable dictionary-search input with
  debounced `/api/search` dropdown + keyboard navigation; used at every stock
  search location (Home portfolio add, Equity watchlist add, deep-dive
  pickers).
- `Home.jsx` — index cards show value + pointwise change + % from
  `/api/home/indices`; portfolio stock input uses `SearchInput`; no Math.random.
- `Benchmarks.jsx` (new tab) — the four moved benchmark groups (RBI G-Sec,
  US Treasury 10Y, SGB, RBI vs US Fed repo) as chart cards (PNG from backend)
  plus the macro indicator section grouped by category from `/api/macro`.
- `Indices.jsx` (new tab) — searchable/sortable table of the full index
  universe with O/H/L/C + year low/high; selecting a row shows its backend
  PNG chart. P8-B: the table body is virtualized with
  `@tanstack/react-virtual` once the visible row count reaches
  `VIRTUALIZE_THRESHOLD = 30` (fixed-height rows, overscan 10, `aria-hidden`
  spacer rows preserve real table semantics, sticky header inside a
  `max-h-[70vh]` scroll container); below the threshold all rows render
  directly.
- Frontend optimization (P8-B, roadmap 8.4; measurements in
  `docs/PERF.md`): every top-level tab in `App.jsx` is code-split with
  `React.lazy` behind a single `<Suspense>` boundary with a themed
  black/gold "Loading…" fallback (`KiteStatus` stays eager in the topbar);
  the build emits one JS chunk per tab plus shared chunks and the entry
  chunk no longer carries page code. `ChartImage`, `RiskPanel`,
  `PortfolioRiskCard` and the Indices table rows are `React.memo`-wrapped
  (all props are primitives / stable `useCallback` handlers) so polling and
  filter-typing re-renders skip untouched chart/risk cards.
- `MarketAnalysis.jsx` — benchmark charts removed (moved to Benchmarks); keeps
  USDINR (backend series), IndexContribution, AppInfoCard; mock data removed.
- `Commodities.jsx` / `Currency.jsx` — no Math.random placeholders; values
  come from `/api/quotes`, showing "—" when unsynced.
- Deleted: `src/mockData.js`, `ChartDashboard.jsx`, `RBIBondsChart.jsx`,
  `RepoRatesChart.jsx`, `SGBChart.jsx`, `USTreasuryBondsChart.jsx`,
  `USDINRChart.jsx` (replaced by backend-PNG chart cards); the
  `lightweight-charts` dependency is removed from `package.json`.
- `src/components/KiteStatus.jsx` — topbar pill polling
  `/api/auth/kite/status` every 30s; "Connect Kite" opens the login URL in
  the system browser via the allowlisted `shell:open-external` IPC.
- `src/components/System.jsx` — lazy System tab backed by
  `/api/v1/system/status`: DB file/size, provider and scheduler cards, job
  next/last-run table with status badges, and data-freshness rows (amber when
  past the simple daily/monthly staleness thresholds). Loading, empty and API
  error states are explicit. **Export diagnostics** fetches the authenticated
  ZIP as a blob, downloads an object URL and revokes it after the click.
- Risk analytics UI (P7-D, roadmap 7.4): `src/api.js` exposes thin wrappers
  over the analytics endpoints — `getVar(symbol, method, confidence)`,
  `getVolatility(symbol, model)`, `getPortfolioRisk(weights, confidence)`
  (POST via the new `apiPost`, same bearer auth) and
  `getVarBacktest(symbol, confidence)`. Non-2xx responses throw `ApiError`
  carrying the HTTP status and the parsed `{error: {code, message}}`
  envelope so the UI renders explicit states.
- `Equity.jsx` stock deep dive — selecting a watchlist row (click) or any
  symbol via `SearchInput` opens the deep dive: backend PNG chart
  (`ChartImage`) plus `src/components/RiskPanel.jsx` (VaR/ES with
  method selector historical/parametric/montecarlo and confidence 95%/99%,
  EWMA/GARCH volatility current + annualized, and the VaR backtest summary
  with exceptions vs expected, Kupiec decision and a green/amber/red Basel
  zone badge). Each block is stamped `as of {asOf}` with `n_obs` from its
  own payload; states are loading → data → explicit empty states (422 →
  "Not enough history ({n_obs} obs, need {minimum})", 404 → "Symbol not
  synced") — never placeholder numbers.
- `Home.jsx` portfolio risk card — `src/components/PortfolioRiskCard.jsx`:
  a few symbol + weight-percent inputs (live sum-to-100 check, matching the
  API's sum-to-1 weight rule), POSTs to `/api/v1/analytics/portfolio/risk`,
  and renders VaR/ES, portfolio volatility, undiversified VaR,
  Sharpe/Sortino and the per-symbol Euler component-VaR split as simple
  theme bars, with the `asOf`/`n_obs` stamp and the same explicit
  empty/error states.
- UI/UX: keep the existing black/gold theme (`src/theme.js`).

## Electron / config glue (main agent)
- `electron/main.cjs` optionally spawns the Python backend sidecar
  (`python -m backend.server`, guarded, tolerant of missing Python).
- `index.html` CSP gains `connect-src 'self' http://127.0.0.1:8787` and
  `img-src 'self' data: http://127.0.0.1:8787`.
- `.env.example`, `.gitignore` (`data/`, `.env`, chart cache), README update.

## Testing pyramid
The P10-C pyramid keeps each failure at the cheapest useful layer:

1. **Unit / pure logic** — Python validators, analytics and quant known-answer
   tests, plus React component/API-client tests (`pytest`, `npm test`). Backend
   and quant branch coverage is measured with
   `pytest --cov=backend --cov=quant --cov-report=term-missing`.
2. **Contract** — response schemas, error envelopes, bearer auth, migrations
   and DuckDB boundaries (`pytest tests/test_api_contracts.py
   tests/test_api_auth.py tests/test_migrations.py`).
3. **Integration / fault injection** — sanitized recorded provider responses
   exercise the real validation → upsert → checkpoint path in temporary DuckDB
   files (`pytest tests/test_integration_ingestion.py
   tests/test_fault_injection.py`); malformed data, lock failures and auth
   expiry remain offline and deterministic.
4. **E2E** — `npm run test:e2e` drives Chromium through Vite + the real FastAPI
   sidecar; `npm run test:e2e:electron` builds `dist/` and launches the real
   Electron shell with `_electron.launch({ args: ['.'] })`. Both use the checked-
   in deterministic seeder, a temporary `BAZZAR_DATA_DIR`,
   `SCHEDULER_ENABLED=0`, no Kite configuration/network, and assert readiness,
   navigation, search, chart blobs, not-configured status and a clean console.
   Electron additionally rejects any HTTP 401, proving the bearer handshake.
   Run `npx playwright install chromium` once; web mode is the CI gate and
   Electron is the full-fidelity local release gate.

## Verification
- `python3 -m backend.db` bootstrap smoke test creates the DB from config.
- `python3 -c "from backend.server import app"` import test passes.
- `npm ci && npm run build` succeeds with no lightweight-charts references.

---

# Security rules (P6, roadmap 6.1–6.5)

Binding rules; `SECURITY.md` holds the full threat model and secrets
inventory and is the authoritative pointer for this section.

- **DB safety (6.4):** every DuckDB `.execute()`/`.executemany()` call uses a
  static SQL string with bind parameters. String-interpolated SQL is
  forbidden; the only escape hatch is `backend.backup._sql_string_literal()`
  for the two statements that cannot take bind parameters (`EXPORT/IMPORT
  DATABASE`). Enforced by the AST gate `tests/test_sql_safety.py`. Any
  filesystem path derived from user input (symbol, key, kind) must pass
  through `backend.charts._sanitize_name()` before being joined into a path;
  traversal rejection is tested in `tests/test_path_traversal.py`.
- **IPC validation (6.3):** every `ipcMain.handle` payload is untrusted
  renderer input and must be validated against a zod schema in
  `electron/validation.cjs` before use. The renderer gets no new
  `shell.openExternal` hosts without a code review of the allowlist.
  Permission requests are denied by default
  (`setPermissionRequestHandler`/`setPermissionCheckHandler`); new windows
  and off-origin navigation stay denied.
- **Secrets (6.1):** the secrets inventory in `SECURITY.md` is exhaustive:
  `KITE_API_SECRET` and the Kite access token live in the OS keyring ONLY;
  `.env.example` documents non-secret values with empty placeholders only;
  `.env` stays gitignored. Any new secret added to the codebase must update
  the inventory table first. The tree must stay clean under gitleaks
  (`.gitleaks.toml`) and the detect-secrets baseline (`.secrets.baseline`).
- **Dependency security (6.2):** `make audit` (pip-audit + npm audit
  `--audit-level=high`) runs before every release. Accepted exceptions are
  listed, with justification and review date, in `SECURITY.md` → "Dependency
  audit exceptions"; anything not listed there must be fixed or the release
  is blocked.
