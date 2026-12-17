# Bazzar Terminal — Product Spec (Master)

Version: 1.0 · Author: Shrey & Codex · Date: 2026-03-19

This is the single authoritative spec. Detailed per-phase specs (data layer, quant layer, reports layer) are derived from this file and must not contradict it. When they do, this file wins.

---

## 1. Vision

A **terminal-style**, black-and-gold desktop app for a **single local user** (Shrey) covering Indian and international markets: equities, indices, commodities, currencies, and macro/rates. Optimized for **information density and speed**, not consumer web polish. Free/public data first. Bloomberg-like look, zero subscription cost.

**What it is not:** a multi-user SaaS, a web service, a trading/execution platform, a portfolio accounting system.

## 2. Non-negotiables

- **Desktop-first.** Electron shell, local-only persistence. Keyboard navigation and dense grids.
- **Black & gold theme.** Dark background, gold accents, tabular numerals, monospace numbers. No light mode in v1.
- **Free data only.** No paid data subscriptions. Respect source terms and rate limits; cache aggressively.
- **No secrets in the repo.** All keys in `.env` (git-ignored) or OS keyring. `.env.example` ships placeholder keys only.
- **Provider abstraction.** Every data call goes through a provider interface. Never bind UI code directly to a single vendor SDK.
- **No fabricated numbers, ever.** If a source is down or a table is empty, render an explicit "data unavailable" / "awaiting data sync" state with a manual refresh action. Never ship `random()` series or hard-coded index levels — an empty store is a legitimate state the UI must render honestly.

## 3. Target user & use cases

Single user: Shrey. Daily workflow:

1. Open the terminal, glance at the home dashboard (indices, macro, alerts).
2. Drill into a symbol's fundamentals and news.
3. Run a quant analysis (VaR, backtest) on a symbol or portfolio.
4. Pull a market overview and export a PDF.
5. Browse macro regime and compare cross-asset performance.

## 4. Tech stack

| Layer | Choice | Why |
|---|---|---|
| Shell | **Electron** | Local desktop app, filesystem + keyring access, offline cache |
| Frontend | **React 18 + Vite + TypeScript** | Fast iteration, typed UI |
| Styling | **Tailwind CSS** + custom theme tokens | Consistent black/gold system |
| Charts | **lightweight-charts** (TradingView OSS) + **Recharts** for non-timeseries | Dense financial charts, free license |
| Tables | **TanStack Table** | Sortable/filterable dense grids |
| Data layer | **Python 3.11+, FastAPI** sidecar process | Native access to quant libs (pandas, numpy, scipy, arch, reportlab) |
| Local store | **DuckDB** (primary) + Parquet exports | Analytical queries over time series, zero server |
| Secrets | `.env` + OS keyring via `keyring` | Never commit credentials |
| Reports | **reportlab / matplotlib** for PDF+charts | Programmatic PDF with embedded charts |
| Backups | Parquet snapshot + zip | Portable, restorable |

The Electron shell spawns the Python/FastAPI sidecar on launch (loopback only, `127.0.0.1`) and shuts it down on quit. Frontend talks to it over local HTTP.

## 5. Architecture

```
┌─────────────────────────────────────────────────┐
│  Electron main process                          │
│  - window, menu, keyring, lifecycle             │
│  - spawns Python sidecar (127.0.0.1)            │
└───────────────┬─────────────────────────────────┘
                │
┌───────────────▼─────────────────────────────────┐
│  React renderer (Vite build)                    │
│  pages/ components/ store/ charts/              │
└───────────────┬─────────────────────────────────┘
                │  local HTTP (JSON)
┌───────────────▼─────────────────────────────────┐
│  FastAPI sidecar (backend/)                     │
│  providers/  analytics/  reports/  jobs/        │
│  DuckDB ◄── sync jobs ◄── external data sources │
└─────────────────────────────────────────────────┘
```

**Top-level repo layout (target):**

```
bazzar/
  electron/          # main process, preload, window, keyring IPC
  src/               # React renderer
    components/  pages/  charts/  store/  hooks/  styles/
  backend/
    providers/       # yahoo, kite, openalgo, fred, worldbank, ogd, eodhd
    analytics/       # VaR, volatility, portfolio risk, backtesting
    reports/         # PDF + chart generation
    jobs/            # scheduled sync jobs (stocks, indices, macro, benchmarks)
    db/              # duckdb schema, migrations, queries
    api/             # FastAPI routers
    tests/
  tests/             # frontend tests
  scripts/           # setup, verify, migrate
  SPEC.md  README.md  SECURITY.md  CHANGELOG.md
  .env.example  pyproject.toml  package.json
```

## 6. Page inventory (v1)

| # | Page | Route | Contents |
|---|---|---|---|
| 1 | **Login** | `/login` | Local profile selector + optional password. No real auth in v1 — it's a desktop gate, not security. |
| 2 | **Home** | `/home` | Index tiles (Nifty/Sensex/BankNifty etc.), macro snapshot, watchlist movers, data-freshness indicators. |
| 3 | **Equity** | `/equity/:symbol` | Price chart, fundamentals grid, ratios, news feed, earnings events. |
| 4 | **Commodities** | `/commodities` | Gold/silver/crude/natgas tiles, INR conversions, historical charts. |
| 5 | **Currency** | `/currency` | USDINR/EURINR/GBPJPY etc., charts, central-bank context. |
| 6 | **Market Analysis** | `/analysis` | Sector performance, advance/decline, cross-asset comparison, relative strength. |
| 7 | **International Markets** | `/international` | US/EU/Asia indices, UST yields, DXY, global commodities. |
| 8 | **Scraper** | `/scraper` | Admin/test-bench: trigger a source fetch, inspect raw response, validation report, last-run log. |
| 9 | **Reports** | `/reports` | Generate market overview / single-stock / macro / portfolio-risk PDFs. Export history. |
| 10 | **Quant Lab** | `/quant` | VaR, volatility, correlation, portfolio risk, backtesting UI. |

Global chrome: top command bar (symbol search), left nav, status bar (data freshness, sync status, last error).

## 7. Design system

- **Colors:** background `#0a0a0a` / panel `#121212` / border `#2a2a2a`; primary gold `#d4af37`; text `#e5e5e5`; up `#26a69a`; down `#ef5350`.
- **Typography:** UI in Inter/system sans; all numerals in a tabular monospace (`JetBrains Mono` or `IBM Plex Mono`).
- **Density:** compact rows (28–32px), sticky table headers, keyboard navigable.
- **Components:** Panel, DataGrid, StatTile, TimeSeriesChart, Ticker, TabBar, CommandPalette, StatusBar, Toast.
- **States:** every panel must have loading / empty / error / stale states. No fabricated placeholder numbers.

## 8. Data sources (free/public first)

| Source | Use | Notes |
|---|---|---|
| **Yahoo Finance** (`yfinance`) | Equities, indices, FX, commodities, global | Unofficial; rate-limit aware; primary free workhorse |
| **Zerodha Kite Connect** | Live-ish Indian quotes, historical | Requires user's own API key + daily login token |
| **OpenAlgo** | Algo/broker bridge | Optional, self-hosted; user's own broker account |
| **FRED** | Macro (US/global) | Free API key |
| **World Bank** | Macro (country) | No key |
| **data.gov.in (OGD)** | India macro | Free API key |
| **EODHD** | Fundamentals/EOD fallback | Free tier, key |

Every provider implements a common interface: `get_quote`, `get_history`, `get_fundamentals`, `search` (where applicable) with normalized return types. Provider failures degrade gracefully and are surfaced in the status bar.

## 9. Data model (DuckDB, conceptual)

- `instruments(symbol, name, exchange, asset_class, currency, ...)`
- `prices_daily(symbol, date, open, high, low, close, volume, source)` — PK `(symbol, date)`
- `fundamentals(symbol, as_of, metric, value)`
- `macro_series(series_id, date, value, source)`
- `events(symbol, date, type, payload)`
- `news(symbol, ts, headline, url, source)`
- `jobs_log(job, started_at, finished_at, status, rows, error)`
- `settings(key, value)`

Idempotent upserts keyed on natural keys. All writes log to `jobs_log`.

## 10. Sync jobs

Scheduled (user-configurable) + manual trigger from Scraper page:

- `sync_prices` — daily bars for tracked symbols
- `sync_indices` — index levels
- `sync_macro` — FRED/WB/OGD series
- `sync_benchmarks` — cross-asset benchmark set
- `sync_news` — headlines for watchlist

Each job: fetch → validate → upsert → log. Rate-limit aware with backoff. Never block the UI.

## 11. Security

- Secrets in `.env` (git-ignored) or OS keyring; never in source, logs, or committed configs.
- `.env.example` documents required keys with placeholders.
- Sidecar binds to `127.0.0.1` only; random or fixed local port; no remote exposure.
- No telemetry, no external calls except the configured data providers.
- Dependencies pinned; `SECURITY.md` documents threat model and update policy.

## 12. Local HTTP API contract

All routes served by the Python sidecar. Base: `http://127.0.0.1:8787` (port via
`BAZZAR_API_PORT`). JSON responses; errors as `{"error": "..."}` with a 4xx/5xx
status. **CRITICAL: never fabricate numbers.** When nothing has been synced yet,
numeric fields are `null` / lists are empty and the renderer shows an "awaiting
data sync" state. Chart `.png` endpoints return a 404 JSON error when there is
no data — never a synthetic series.

- `GET /api/health` → `{ok: true, db: "<duckdb path>", version}`
- `GET /api/home/indices` → `[{name, symbol, value, change, changePct, asOf}]`
  (order per `backend/db_config.json:home_indices`)
- `GET /api/indices` → `[{symbol, name, exchange, open, high, low, close,
  yearHigh, yearLow, asOf}]`
- `GET /api/indices/{symbol}/chart.png` → PNG daily candles
- `GET /api/stocks/{symbol}/chart.png?exchange=NSE` → PNG daily candles
- `GET /api/search?q=<text>&limit=10` → `[{symbol, name, exchange}]`,
  dictionary-method ranking: prefix matches, then substring, then token matches
- `GET /api/quotes?symbols=A,B,C` → `{symbols: {A: {value, change, changePct,
  asOf} | null, ...}}`
- `GET /api/benchmarks` → `{groups: [{key, title, unit, series: [{name,
  latest, change, asOf}]}]}`
- `GET /api/benchmarks/{key}/chart.png` → PNG multi-series lines
- `GET /api/macro` → `[{key, title, category, unit, frequency, source,
  sourceUrl, latest, period, change}]`
- `GET /api/jobs` → `[{id, name, next_run, last_run: {status, started_at,
  finished_at, detail} | null}]`, including jobs whose scheduler is disabled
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
- `GET /api/meta/ingestion` → `{freshness, recent_runs}` audit (P2)
- `GET /api/meta/rejects` → quarantined rows that failed write validation (P2)
- `GET /api/auth/kite/login-url` → `{url}` Kite redirect-login URL (P3)
- `GET /api/auth/kite/callback?request_token=...` → exchanges the token,
  stores session in the OS keyring (P3; bearer-exempt — external redirect)
- `GET /api/auth/kite/status` → non-secret `{configured, authenticated, user,
  login_time, expires_hint}` (P3)
- `POST /api/auth/kite/disconnect` → `{status: "disconnected"}` (P3)
- `GET /api/analytics/var?symbol&method=historical|parametric|montecarlo&confidence`
  → `{symbol, method, confidence, var_pct, var_value: null, es_pct, n_obs,
  asOf, source, cached}`; `var_value` is always null (no position size tracked)
- `GET /api/analytics/volatility?symbol&model=ewma|garch` → `{symbol, model,
  current_vol, annualized_vol, params, n_obs, asOf, source, cached}`;
  `annualized_vol` is null for EWMA (garch only)
- `POST /api/analytics/portfolio/risk` body `{weights: {symbol: w, ...},
  confidence}` (weights must sum to 1) → `{symbols, weights, confidence,
  var_pct, es_pct, portfolio_volatility, undiversified_var, component_var,
  sharpe, sortino, n_obs, asOf, source, cached}`; Sharpe/Sortino null until
  free-risk data exists
- `GET /api/analytics/backtest/var?symbol&confidence` → `{symbol, method,
  confidence, window, n_obs, exceptions, exception_rate,
  expected_exceptions, kupiec: {lr, p_value, decision}, christoffersen,
  basel_zone, asOf, source, cached}` (rolling 1-step 250-day window)
  Analytics failures: 400 unknown symbol/method/model, 404 symbol-not-synced,
  422 `insufficient_data` / weights-not-summing-to-1 (P7-B).

## 13. Renderer ↔ backend wiring

- `src/api.js` — single access point for the backend. `API_BASE` from
  `VITE_API_BASE` (default `http://127.0.0.1:8787`). Exports `apiGet`,
  `chartUrl`, `quoteFor`, `indexName` and the P7-D analytics wrappers
  (`getVar`, `getVolatility`, `getPortfolioRisk`, `getVarBacktest`).
  Renderer code NEVER calls provider libraries directly.
- `src/components/ChartImage.jsx` — fetch→blob→object URL with `?v=asOf`
  cache busting, explicit loading/empty/error states.
- `src/components/Card.jsx` — every card renders `asOf` / `source` / `stale`
  badges and loading/empty/error states; numbers are null-safe (`—`, never
  fabricated).
- `src/components/Topbar.jsx` — global symbol search bound to `/api/search`;
  selecting an Equity result opens `/equity/:symbol`.
- `src/components/KiteStatus.jsx` — topbar pill polling
  `/api/auth/kite/status` every 30s; "Connect Kite" opens the login URL in
  the system browser via the allowlisted `shell:open-external` IPC.
- `src/components/System.jsx` — lazy System tab backed by
  `/api/v1/system/status`: DB file/size, provider and scheduler cards, job
  next/last-run table with status badges, and data-freshness rows (amber when
  past the simple daily/monthly staleness thresholds). Loading, empty and API
  error states are explicit. **Export diagnostics** fetches the authenticated
  ZIP as a blob, downloads an object URL and revokes it after the click.
- Pages: Home/Indices/Equity/Commodities/Currency/Market Analysis/
  International Markets are driven by the API contract above; Scraper is a
  read-only test-bench panel (no mock data).
- Electron shell (`electron/main.js`, `preload.js`, `tray.js`): spawns the
  Python sidecar on 127.0.0.1 with a health poll, context-isolated preload
  exposing a minimal `window.bazzar` IPC API (`getVersion`, `getApiPort`,
  `backendStatus`, `openExternal` allowlist), and a tray with show/hide/quit.

## 14. Analytics contract (P7, roadmap 7)

**Conventions (P7-B):** daily log returns from stored closes; default
confidence 0.99; `asOf` = last bar date; `source` = "daily_ohlcv" (no live
feeds); annualization ×√252. Optional math dependencies (numpy/scipy/arch)
are lazy-imported — the API runs without them (clear 503 per route).

- `analytics/var.py` — historical (empirical quantile, optional Cornish-Fisher),
  parametric (normal / Student-t), and `monte_carlo` (10,000 deterministic-
  seeded paths). All share the same result shape.
- `analytics/volatility.py` — EWMA (RiskMetrics λ=0.94) and `garch(1,1)`.
- `analytics/portfolio.py` — correlation, portfolio volatility, historical
  portfolio VaR/ES, marginal + component VaR, undiversified VaR, Sharpe and
  Sortino (null until free-risk data exists). Weights must sum to 1.
- `analytics/backtest.py` — rolling 1-step VaR over a 250-day window,
  exception counting, Kupiec POF + Christoffersen independence/coverage,
  Basel traffic-light zone.
- Results cached in the `analytics_cache` table keyed on the request params
  and the underlying bar count/last date — cached results are invalidated
  automatically when new data arrives.

## 15. Execution roadmap (phases)

Each phase lands as a reviewable PR with tests + verification notes.

1. **Foundation & shell.** Repo scaffold, Electron + Vite + React + Tailwind, black/gold theme, Python sidecar boot, DuckDB schema, `.env.example`, SECURITY/README/CHANGELOG.
2. **Providers & first data.** Provider interface, yahoo + FRED + World Bank + OGD, sync jobs, jobs_log, Scraper test-bench.
3. **Home & core pages.** Home dashboard, index tiles, macro snapshot, navigation, status bar.
4. **Equity & news.** Equity page, fundamentals, charts, news feed, events.
5. **Cross-asset pages.** Commodities, currency, international markets.
6. **Quant layer.** VaR, volatility, correlation, portfolio risk, backtesting + tests.
7. **Reports layer.** PDF generators + chart embedding + export history.
8. **Kite/OpenAlgo integration.** Optional broker connectivity, daily-token flow, EODHD fallback.
9. **Polish.** Command palette, keyboard nav, density pass, performance, backups, packaging.

## 16. Acceptance criteria (v1)

- App launches offline with cached data and shows freshness honestly.
- All 10 pages render real or explicitly-empty data; zero fabricated numbers.
- A sync job runs end-to-end and is inspectable in Scraper.
- Quant analyses run on cached data and are unit-tested.
- At least one PDF report exports with embedded charts.
- No secrets committed; `scripts/verify` passes; tests green.

## 17. Open decisions

- Local "login" is a gate, not authentication — confirm acceptable for single-user desktop.
- Kite daily token UX (manual paste vs local OAuth listener) — decide in phase 8.
- Packaging targets (Windows first? macOS?) — confirm before phase 9.
