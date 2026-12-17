# Bazzar Terminal

Windows desktop financial terminal built with Electron + Vite + React +
Tailwind CSS, a local FastAPI/DuckDB backend, and a 187-module Python quant
library.

The installer ships:

1. **Bazzar Terminal** — the Electron shell and production `dist/` renderer,
   with market views, interactive charts, a scraper test-bench, System status
   and diagnostics, and update notifications.
2. **Runtime payload** — `backend/`, `quant/`, Electron manifests, the built
   renderer, Python requirements and configuration templates under
   `resources/repository/`. Tests, docs, caches, local data, logs and credentials
   are excluded. The backend runs from this payload; legacy archives do not.

## Prerequisites

- Node.js 20+ and npm
- Python 3.11+ with a working OS keyring (the installer does **not** embed a
  Python runtime). Set `BAZZAR_PYTHON` if the interpreter is not `python` /
  `python3`.
- NSIS (`makensis`) to produce the installer (Windows recommended); the unpacked
  Windows app can be cross-built on Linux, and the custom NSIS step also supports
  a Linux makensis binary.

## Quickstart — Kite Connect

1. Create a Kite Connect app and obtain its API key/secret at
   <https://developers.kite.trade>.
2. Install dependencies and create the local, gitignored configuration:

   ```bash
   python -m venv .venv
   . .venv/bin/activate                 # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   npm install
   cp .env.example .env                 # Windows: copy .env.example .env
   ```

3. In `.env`, set `KITE_API_KEY=<your-api-key>` and
   `MARKET_DATA_PROVIDER=kite`. Never put the API secret or access token in
   `.env`. Store the secret once in the OS keyring (the prompt hides input):

   ```bash
   python -m backend.kite_auth set-secret
   ```

4. Launch the app. For development, start Vite and then Electron in a second
   terminal; Electron starts the authenticated Python sidecar automatically:

   ```bash
   npm run dev
   # second terminal:
   VITE_DEV_SERVER_URL=http://localhost:5173 npm start
   ```

   Click **Connect Kite** in the topbar, complete the Zerodha login, and return
   to the app. Kite access tokens expire daily, so reconnect each trading day.
5. Seed the instrument master and perform the initial checkpointed daily-bar
   backfill, index sync, and macro/open-data sync:

   ```bash
   python -m backend.sync_instruments --provider kite
   python -m backend.fetch_daily --provider kite       # initial 10-year backfill
   python -m backend.fetch_indices --provider kite
   python -m backend.sources.sync_all                  # macro + open data + quality checks
   ```

   `fetch_daily` defaults to the last ten years and resumes from its checkpoint
   after interruption. While the app/API sidecar remains running, the scheduled
   jobs take over EOD bars, macro sync, backups and reconciliation. See
   [docs/RUNBOOKS.md](docs/RUNBOOKS.md) for authentication, stale-data,
   scheduler, backup/restore and diagnostics procedures.

## Build the renderer

```bash
npm run build     # outputs dist/
```

## Build the Windows installer

Recommended wine-free path (works on Windows with NSIS installed and on Linux
with the makensis binary cached by electron-builder):

```bash
npm run dist:win:nsis
```

This first builds `release/win-unpacked/` with electron-builder and then
compiles `installer/BazzarTerminal.nsi` into
`release/Bazzar Terminal Setup <version>.exe` (NSIS, x64).

Alternatively, on Windows or a Linux machine with wine installed, the standard
electron-builder NSIS pipeline also works:

```bash
npm run dist:win
```

Installer behavior:

- Per-user install under the default Windows per-user app directory
- User can choose the installation directory (`oneClick: false`,
  `allowToChangeInstallationDirectory: true`)
- Creates desktop and Start Menu shortcuts ("Bazzar Terminal")
- Installs the verified runtime payload to `resources/repository/`
- Uses the system Python selected by `BAZZAR_PYTHON`; install
  `resources/repository/requirements.txt` into that interpreter before using
  backend features (Python itself is not bundled)
- No network access is required after installation to launch the shell; Kite and
  open-data synchronization naturally require network access

## Security model

- `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`
- Renderer talks to the main process only through the narrow, context-isolated
  `window.bazzar` preload API:
  - `getApiToken()` — per-launch bearer token for the local API (P5)
  - `getAppInfo()` — app/version/repository-payload information
  - `scraperStart/Pause/Resume/Cancel/GetStatus/Analyze` + `onScraperStatus`
    — scraper test-bench control and status pushes
  - `checkForUpdates()` — update-notification check
  - `openExternal(url)` — allowlisted https URLs only (Kite login)
- A Content-Security-Policy is set in `index.html`; new windows and external
  navigation are denied in the main process, and every renderer permission
  request is denied and logged (P6).
- Every IPC payload from the renderer is validated against a zod schema
  (`electron/validation.cjs`, P6) before the main process touches it.
- **Full security documentation lives in [SECURITY.md](SECURITY.md)** —
  threat model, token lifecycle, secrets inventory, and the dependency-audit
  exceptions list. Run the audits locally with `make audit` (pip-audit +
  npm audit) and `make secrets` (gitleaks / detect-secrets).
- **Local API hardening (P5):** the FastAPI sidecar binds `127.0.0.1` only,
  so it is never reachable off-machine. At every launch the main process
  generates a random 32-byte hex bearer token, hands it to the sidecar via
  `BAZZAR_API_TOKEN`, and the renderer attaches it as
  `Authorization: Bearer <token>` on every request — other local processes
  (and web pages) cannot read your market data. CORS is locked to the Vite
  dev origins plus the `"null"` origin of packaged `file://` pages. Running
  `python -m backend.server` directly without `BAZZAR_API_TOKEN` keeps the
  API open as a documented development fallback.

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

The **Scraper** tab is a safe test-bench for product testing. All scraping,
parsing, CSV writing, and analysis run in the Electron **main process**
(`electron/main.cjs`); the renderer only calls the narrow IPC API listed
above. The legacy Go/Fyne scraper under `archive/` remains source-only, is not
included in the runtime payload, and is **not** a runtime dependency (its
`main.go` still points at a placeholder URL).

Modes:

- **Offline sample data (required, no network):** generates a deterministic
  OHLCV dataset (8 symbols × 60 trading days) and writes it, in chunks, to
  `daily_ohlcv.csv` under Electron `app.getPath('userData')`.
- **Fetch CSV/JSON URL (optional):** downloads a CSV or JSON document through
  the main process (`http`/`https`, redirects + size/timeout limits), parses
  it, and writes the normalized rows to the same output file.

Column normalization accepts `Ticker`/`Symbol`, `Open`, `High`, `Low`,
`Close`, `Volume`, and an optional `Date` (case-insensitive, with a few common
aliases). Malformed rows are skipped and counted; empty or unparseable input
returns a structured error instead of crashing.

Controls: **Start**, **Pause**, **Resume**, **Cancel**, **Analyze CSV**. The
tab shows live status/progress (pushed over `scraper:status` events), the
output path, analysis cards (row count, unique symbols, date range,
average/min/max close, total volume, top absolute close-to-open movers), and a
25-row data preview.

## Update notifications

This is a notification mechanism, **not** a full auto-updater.

- The packaged manifest `electron/update-manifest.json` ships inside the app
  (`electron/**` is part of the electron-builder file set) with fields
  `enabled`, `latestVersion`, `message`, `url` (GitHub releases page), and
  `publishedAt`.
- `window.bazzar.checkForUpdates()` (IPC `update:check`) compares the running
  app version (`app.getVersion()`) against the manifest's `latestVersion`.
  When `enabled` is true and `latestVersion` is at least the running version,
  the renderer shows a dismissible banner with the message and releases URL.
- The staged `docs/ci/release.yml` updates `latestVersion`, the release message,
  and the ISO `publishedAt` timestamp after each successful tagged installer
  upload, then commits that manifest to `main`. A release only notifies older
  installations when its `latestVersion` is newer than the running app.
- An optional remote manifest URL can be supplied via the
  `BAZZAR_UPDATE_MANIFEST_URL` environment variable; if the remote fetch
  fails, the packaged manifest is used as a fallback.

## Project layout

```
electron/main.cjs      Electron main process (secure defaults + IPC + scraper/update services)
electron/preload.cjs   Context-isolated preload (window.bazzar)
electron/update-manifest.json  Packaged update-notification manifest
installer/icon.base64    Text-encoded app icon (decoded to build/icon.ico)
scripts/prepare-icon.cjs Decodes the app icon before packaging
scripts/prepare-payload.cjs  Deterministically stages the allowlisted runtime payload
scripts/verify-payload.cjs   Verifies exact payload files and byte-for-byte copies
src/                   React app (theme, components, API client)
backend/               FastAPI sidecar + DuckDB data layer + fetchers + charts
quant/                 187-module quant analytics library (risk, copulas,
                       timeseries, portfolio, stats, pricing) — pure functions
archive/               Legacy JSX drafts + Go scraper prototype (reference only)
tests/                 pytest suite (unit, contract, integration, fault injection)
e2e/                   deterministic offline Playwright journey + fixture seeder
playwright.config.ts   web (CI) and Electron (full-fidelity local) projects
build/repository/      Staged repository payload (generated, git-ignored)
dist/                  Vite production build output
release/               electron-builder installer output
requirements.txt       Python runtime dependencies
requirements-dev.txt   Python dev tooling (pytest, ruff, mypy, pre-commit)
pyproject.toml         Python project + ruff/mypy/pytest configuration
SPEC.md                Product/installer/data-platform specification
ARCHITECTURE.md        System architecture and hard rules
docs/RUNBOOKS.md        Operator troubleshooting and recovery procedures
CHANGELOG.md           Release history
```

## Testing and quality gates

```bash
make setup     # pip install -r requirements-dev.txt && npm install && pre-commit install
make check     # ruff + mypy + pytest + eslint + prettier + vitest + build (= CI)

pytest         # offline Python unit, contract, fault-injection and integration tests
pytest --cov=backend --cov=quant --cov-report=term-missing  # branch-aware coverage
npm run lint
npm test       # Vitest renderer + Electron validation tests
npm run build
npm run test:e2e                 # web: seeded DuckDB + FastAPI + Vite + Chromium
npm run test:e2e:electron        # production renderer + Electron + authenticated sidecar
```

Coverage settings live in `pyproject.toml`; integration tests replay sanitized
recorded responses into temporary DuckDB files and never require credentials.

### End-to-end tests (P10-C)

Install the backend and Node dependencies, then install Playwright's Chromium
once and run the CI-friendly web journey:

```bash
pip install -r requirements.txt
npm install
npx playwright install chromium
npm run test:e2e                 # seed DuckDB + start FastAPI/Vite + Chromium
npm run test:e2e:list            # compile/list without launching services
```

For the full-fidelity Electron journey (which also verifies the per-launch
bearer handshake and rejects HTTP 401 responses), use:

```bash
npm run test:e2e:electron        # builds dist/, launches Electron with args ['.']
# On a headless Linux host with xvfb installed:
xvfb-run -a npm run test:e2e:electron
```

Both modes run the same offline flow against a fresh temporary DuckDB seeded by
`e2e/seed_fixture.py`: boot/readiness, Home/Indices/Benchmarks/Equity navigation,
dictionary search, non-empty chart blobs, Kite-not-configured, and zero console
or page errors. The scheduler and provider credentials are disabled; the host
keyring is never touched. Web setup starts and stops FastAPI and Vite itself.
Set `BAZZAR_PYTHON=/path/to/python` if the backend interpreter is not `python3`.
On Linux, an existing system browser can be selected without a download:

```bash
PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH=/usr/bin/chromium npm run test:e2e
```

HTML reports and failure traces are written to `playwright-report/` and
`test-results/` (both gitignored). The staged `docs/ci/e2e.yml` runs web mode on
Ubuntu and uploads those artifacts; Electron mode is the local release check.

CI runs on every push/PR: Python gate (ruff, mypy, pytest), Node gate
(eslint, prettier, vitest, vite build), and a gitleaks secret scan. Once the
staged workflow is copied, the offline web E2E gate runs as well.
Dependabot watches pip, npm, and GitHub Actions.

## Data platform (v1.2.0)

Version 1.2.0 adds a local Python data layer that replaces all dummy data and
the TradingView/lightweight-charts components:

- **DuckDB storage** — the entire database is created from a single
  configuration file, `backend/db_config.json` (tables, the full NSE/BSE/MCX
  index universe, the macro-indicator registry, and the fetch policy).
  Bootstrap it with `python -m backend.db`.
- **Kite Connect market data (primary, P3)** — `backend/providers/kite.py`
  uses the official Zerodha Kite Connect API. Create an app at
  <https://developers.kite.trade>, put the non-secret `KITE_API_KEY` in `.env`,
  and store the API secret in the OS keyring with
  `python -m backend.kite_auth set-secret` (the secret and the daily access
  token never touch `.env`/DB/git). Click **Connect Kite** in the topbar once
  per day (Kite tokens expire daily), then sync the instrument master with
  `python -m backend.sync_instruments --provider kite` and backfill with
  `python -m backend.fetch_daily --provider kite`.
- **Provider fallbacks** — `MARKET_DATA_PROVIDER=openalgo` (self-hosted
  OpenAlgo + Motilal Oswal; credentials in gitignored `.env`) or
  `nse_bhavcopy` (free official NSE end-of-day archives, no credentials).
- **Daily timeframe only** — to respect API rate limits, only daily (`D`)
  candles are fetched, in strict alphabetical symbol order, with a
  `fetch_checkpoint` table so an interrupted pull resumes where it stopped
  (`python -m backend.fetch_daily`, `python -m backend.fetch_indices`).
- **Local Python charts** — charts are rendered locally with matplotlib
  (`backend/charts.py`) and served as PNGs by the FastAPI server
  (`python -m backend.server`, default `http://127.0.0.1:8787`). The Electron
  shell spawns this sidecar automatically when Python is available
  (`BAZZAR_BACKEND=0` disables it).
- **New tabs** — **Benchmarks** (RBI G-Sec, US Treasury 10Y, SGB, RBI vs US
  Fed repo rates, plus macro/micro economic indicators with official sources)
  and **Indices** (the full index universe with OHLC and year low/high). The
  homepage index cards show the current value, pointwise change, and
  percentage change, and every stock search box uses dictionary-method
  search prediction (`/api/search`).
- **Risk analytics (v1.9.0, P7)** — per-symbol VaR/ES (historical,
  parametric, Monte Carlo), EWMA/GARCH volatility and a Kupiec/Basel-zone
  VaR backtest in the Equity stock deep dive, plus a portfolio risk card on
  Home (VaR/ES, Sharpe/Sortino, component-VaR bars) — all served by
  `/api/v1/analytics/*` over the standardized `quant/` library, with
  explicit insufficient-history/not-synced empty states and an `asOf` stamp
  on every number (never fabricated).

### Scheduled jobs

With the API sidecar running, APScheduler runs in Asia/Kolkata time: Kite auth
check at 08:00 every day, equity/index EOD pulls at 18:30 Monday–Friday
(skipping known NSE holidays), macro/open-data sync at 19:00 daily, DuckDB
backup at 19:30 daily, and data-quality reconciliation at 20:00 Sunday. Runs
are audited in DuckDB; after an outage each established job catches up only its
latest missed occurrence, while a fresh install does not backfill missed jobs.
Set `SCHEDULER_ENABLED=false` to disable dispatch, inspect `GET /api/v1/jobs`,
or manually trigger a job with `POST /api/v1/jobs/{job_id}/run`.

For installation, Kite authentication and the initial manual sync commands, see
[Quickstart — Kite Connect](#quickstart--kite-connect). To run only the API in
development, use `python -m backend.server` (default `127.0.0.1:8787`).
