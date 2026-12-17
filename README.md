# Bazzar Terminal

A black-and-gold, terminal-style **desktop app for Indian and international markets** — equities, indices, commodities, currencies, macro, quant analytics, and PDF reports. Single local user. Free/public data only. No fabricated numbers, ever.

See **`SPEC.md`** for the authoritative product spec, **`SECURITY.md`** for the security model, **`CHANGELOG.md`** for history.

## Current status

- **v1.12.0 (2026-10-12) — P10-A scheduled job engine (roadmap 10.3).**
  `backend/scheduler.py` runs the five CLI jobs as in-process
  `func_name(interval_minutes, full_backfill)` callables (no subprocesses):
  equity sync 30, index sync 15, macro sync 60 (monthly TTL ~31d), benchmark
  sync 30, offline Parquet backup daily. APScheduler's cron trigger uses
  `exchange_calendar.IST` for daily equity/macro/backup at 09:45/14:00/19:30,
  `misfire_grace_time=300`, and `coalesce=True`. `index-sync` and
  `benchmark-sync` use plain intervals (`minutes=15/30`); `IntervalTrigger`
  does not accept an exchange timezone, so these remain host-UTC intervals.
  Each run uses the `bazzar-job-<id>` SQLite advisory lock, catches missed
  single-run catch-up on start, and records `running` →
  `success|partial|failed|missed-catchup` with timestamps/details in
  `scheduled_job_runs`. Missed catch-up retains its audit status instead of
  overwriting the terminal outcome with success. An unhandled exception is
  logged with `get_logger` and `logger.exception` (structured JSON), never
  leaves a perpetual running audit row, and does not crash APScheduler.
  `SCHEDULER_ENABLED` defaults to true in app/tests, but the sandbox uses
  `SCHEDULER_ENABLED=false` (directed by the environment rules).
  `GET /api/v1/jobs` always returns all five jobs; `POST
  /api/v1/jobs/{id}/run` returns 202, 404 unknown, or 409 already running.
  807 offline pytest, 37 vitest, Playwright web + Electron E2E, npm
  lint/build, ruff/mypy, and frozen DuckDB analytics benchmarks are green.
- Prior phases: **P9-B Electron packaging** (electron-builder NSIS/dmg/zip,
  `electron/checksums.py` SHA-512 sidecars, `scripts/verify-install` smoke
  without NSIS elevation, and a localhost manifest notification rather than
  an auto-updater) and **P9-A CI/CD** (GitHub Actions backend/frontend/
  analytics, reproducible offline wheels, validation-gated weekly Kite/OpenAlgo,
  frozen performance benchmarks, and security scanning). Versions/releases/
  README badges are P11-B work. `specs/VALIDATION_LOG.md` keeps implementation
  evidence separate from this operator README.

## Features (as built)

1. **Electron shell** (`electron/main.js`, `preload.js`, `tray.js`): spawns the
   Python/FastAPI sidecar on `127.0.0.1` with health polling, context-isolated
   preload exposing a minimal `window.bazzar` IPC API, and a tray (show/hide/quit).
2. **React + Vite + Tailwind renderer** with Home, Indices, Equity,
   Commodities, Currency, Market Analysis, International Markets, Scraper,
   System), interactive charts, a scraper test-bench, local diagnostics, and an
   admin panel.
3. **Python data layer** (DuckDB + migrations + provider framework). **Primary
   Indian market-data provider is OpenAlgo** (user-supplied broker credentials
   through `BAZZAR_BROKER`), with Kite Connect retained as an optional provider
   and Yahoo Finance for global/reference series. FRED, World Bank, data.gov.in
   (OGD), and optional EODHD cover macro/benchmarks. Sync jobs, provider
   abstractions, schemas, and fixtures live in `backend/`.
4. **Real public data + reproducible analytics.** All numbers come from stored
   provider observations; empty stores render explicit awaiting-data states.
   VaR (historical/parametric/Monte Carlo), EWMA/GARCH volatility, portfolio
   risk, and VaR backtests use daily log returns, ×√252 annualization, and
   `asOf`/`source` metadata.

## Quick start (development)

### Prerequisites

- Node.js 20+ and npm
- Python 3.11+ (3.11/3.12 supported in CI)
- macOS, Linux, or Windows; an OpenAlgo installation/account for Indian live
  data (optional for offline development)

### Install

```sh
python3 -m venv .venv
source .venv/bin/activate              # Windows: .venv\Scripts\activate
pip install -r requirements.txt -r requirements-dev.txt
npm ci
cp .env.example .env                    # then edit only your local .env
```

Do not commit `.env`. Offline fixtures/tests do not require provider tokens.
Set `SCHEDULER_ENABLED=false` for offline development when you do not want
background jobs.

### Run the renderer + sidecar

```sh
npm run dev:electron
# or, in separate terminals:
python -m backend.server                # 127.0.0.1:8787
npm run dev                             # Vite renderer
```

### Run offline sync/backup jobs manually

```sh
python -m backend.cli equity-sync --once
python -m backend.cli index-sync --once
python -m backend.cli macro-sync --once
python -m backend.cli benchmark-sync --once
python -m backend.cli backup
```

CLI flags and provider environment variables are documented in
`specs/07-detailed-implementation.md` and `backend/cli.py`. Scheduled dispatch
uses the same callables; do not run a second scheduler against the same data
directory unless you intend the SQLite advisory lock to reject duplicates.

## System status and diagnostics

The **System** tab reports the local DuckDB size (only the file name is exposed),
market-provider/Kite state, scheduler state, registered jobs and their latest
run, plus real table-level data freshness. Empty stores remain empty rather
than displaying synthetic values. **Export diagnostics** downloads a ZIP through
the authenticated local API with status, all three health reports, migration
state, the latest 100 scheduler/data-quality audit rows, and bounded tails of
rotated logs. Use it when reporting a problem; review the redacted bundle before
sharing because logs can still contain market symbols and local filesystem paths.

Backend logs are JSON lines at `<BAZZAR_DATA_DIR>/logs/bazzar.log`, alongside
console output. Rotation uses 5 MB files and five backups (about 30 MB total).
A logging filter redacts authorization headers and token/secret assignments;
diagnostics performs a second redaction pass and never includes `.env` or
keyring/database exports.

## Scraper test-bench

The **Scraper** tab is a read-only local diagnostics/test-bench panel: it lists
provider/source configuration and validation reports, shows the most recent
sync/audit runs, and offers explicit manual triggers where available. It never
invents sample quotes. Raw responses may contain provider metadata; credentials
are redacted and no response is committed to git. Use the Scraper empty/error
state to distinguish "no data yet" from a provider failure.

## Tests and verification

```sh
pytest -q                         # offline unit/integration suite
npm test                          # Vitest renderer tests
npm run lint && npm run build
npm run test:e2e                  # Playwright web journey (optional)
npm run test:e2e:electron        # packaged Electron journey (optional)
ruff check backend tests
mypy backend
```

The default `pytest.ini` marker configuration keeps provider/network tests
out of offline runs. Never point sandbox tests at real broker accounts.
`specs/VALIDATION_LOG.md` records the commands and results for each phase.

## Packaging and updates

P9-B packaging uses `electron-builder` (`npm run dist`). Windows builds use
NSIS; macOS builds produce DMG/ZIP artifacts. The generated SHA-512 sidecars
are integrity artifacts, not a signature or an auto-update mechanism.
`npm run smoke:dist` / `scripts/verify-install` runs a packaged smoke check
without requesting NSIS elevation. The update notification is a localhost
manifest check only; it does not download or install updates. P11-B owns the
v2.0.0 release, hosted manifests, README badges, and final release docs.

## Documentation map

- `SPEC.md` — authoritative product and renderer/backend contract
- `SECURITY.md` — threat model, secret handling, redaction, and update policy
- `CHANGELOG.md` — release history
- `specs/07-detailed-implementation.md` — provider/job/CLI details
- `specs/VALIDATION_LOG.md` — implementation evidence and benchmarks
- `backend/db_config.json` — instruments, index order, benchmark/macro metadata

## Repository layout

```
electron/       Electron main, preload, tray, packaging helpers
src/            React renderer and Vitest tests
backend/        FastAPI sidecar, providers, DuckDB, analytics, jobs
migrations/     (where present) schema migration fixtures
specs/          Detailed implementation and validation notes
tests/          Offline pytest suite
scripts/        Setup/verification helpers
```

## License and data terms

This is a single-user local terminal, not a multi-user SaaS or an execution
platform. Provider terms, exchange rules, rate limits, and broker agreements
remain the operator's responsibility. No telemetry is sent by the application;
external calls go only to configured data providers and the optional update
manifest endpoint.
