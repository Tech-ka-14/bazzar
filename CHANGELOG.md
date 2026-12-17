# Changelog

All notable changes to this project are documented here. Versions follow
semantic versioning; release dates use the project timeline in `SPEC.md`.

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

## [1.12.0] - 2026-10-12

### Added (P10-A — scheduled job engine, roadmap 10.3)
- `backend/scheduler.py` runs all five existing CLI job callables in-process
  with `func_name(interval_minutes, full_backfill)` dispatch, APScheduler,
  IST cron jobs, `misfire_grace_time=300`, `coalesce=True`, and advisory
  `bazzar-job-<id>` locking.
- Equity (30-minute), index (15-minute), macro (60-minute/monthly TTL),
  benchmark (30-minute), and daily 19:30 IST offline Parquet backup jobs.
  Interval-only index/benchmark jobs intentionally remain host-UTC.
- Durable `scheduled_job_runs` audit records with running → terminal status,
  timestamps, details, and missed-catch-up outcomes. Unhandled exceptions
  are structured-logged without crashing the scheduler.
- `/api/v1/jobs` and `/api/v1/jobs/{id}/run`, plus the deprecated `/api`
  alias, return real status and 202/404/409 responses.
- Offline scheduler tests, API tests, SQL-safety coverage, and updated
  operator documentation.

## [1.11.0] - 2026-10-12

### Added (P9-B — Electron packaging)
- electron-builder NSIS/DMG/ZIP packaging, packaged smoke checks, SHA-512
  checksum sidecars, and notification-only localhost update manifests.
- `scripts/verify-install` and Electron packaging documentation.

## [1.10.0] - 2026-10-12

### Added (P9-A — CI/CD)
- Backend/frontend/analytics CI, offline dependency caching, reproducible
  wheels, frozen analytics benchmarks, security scanning, and validation-
  gated scheduled provider checks.

## [1.9.0] - 2026-10-12

### Added (P8-B — renderer performance)
- Lazy top-level tabs, chart blob loading, loading/empty/error states, and
  Playwright web/Electron journeys.

## [1.8.0] - 2026-10-12

### Added (P8-A — integration and UX)
- Kite status/connect/disconnect UI, provider-aware status, Scraper panel,
  navigation/search wiring, and explicit empty states.

## [1.7.0] - 2026-10-12

### Added (P7-D — analytics API and renderer)
- VaR, volatility, portfolio risk, and backtest endpoints plus renderer
  wrappers, tests, cache metadata, and error envelopes.

## [1.6.0] - 2026-10-12

### Added (P7-C — analytics engine)
- Historical/parametric/Monte Carlo VaR, EWMA/GARCH volatility, portfolio
  risk, Kupiec/Christoffersen coverage tests, and Basel zones.

## [1.5.0] - 2026-10-12

### Added (P6/P7 foundations)
- DuckDB schema/migrations, provider framework, reproducible fixtures, and
  core quant/data contracts.

## [1.0.0] - 2026-03-19

### Added
- Initial product specification, Electron/React/Python scaffold, security
  model, provider plan, and local-only terminal architecture.
