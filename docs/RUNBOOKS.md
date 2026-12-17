# Operations runbooks

These procedures are for the single-user, loopback-only Bazzar deployment. Run
Python commands from the repository root (or the installed
`resources/repository/`) with the same interpreter/environment as the app.
Unless noted otherwise, HTTP paths below are under
`http://127.0.0.1:8787/api/v1`.

Electron-launched APIs require the per-launch bearer token, so prefer the
**System** tab and its diagnostics export for HTTP health information. The
plain `curl` examples are for a development server started with
`python -m backend.server` without `BAZZAR_API_TOKEN`. Do not print, copy, or
share the Electron token. Never put Kite's secret or access token in `.env`, the
database, issue reports, or diagnostics notes.

## Data looks wrong

1. Check **System → Data freshness** for the latest real observation and row
   counts. Then check liveness/readiness and data quality:

   ```bash
   curl http://127.0.0.1:8787/api/v1/health
   curl http://127.0.0.1:8787/api/v1/health/ready
   curl http://127.0.0.1:8787/api/v1/health/data
   ```

   `/health/data` returns the latest `data_quality` row per `(check_name,
   target)`, with info/warn/fail counts. A recent fail makes the overall status
   red; warnings make it amber. Green with an empty `checks` list means no
   checks have run, **not** that correctness has been proven.
2. Inspect `details`, `period`, and `created_at` on the failing rows. Recent
   audit history is also in the diagnostics ZIP as `data_quality.json`; rejected
   market rows are available from `/api/v1/meta/rejects`. To query the audit
   directly:

   ```bash
   python -c "from backend.db import get_connection; c=get_connection(read_only=True); print(c.execute('SELECT check_name, target, period, severity, message, details, created_at FROM data_quality ORDER BY id DESC LIMIT 50').fetchall()); c.close()"
   ```

3. Run reconciliation after correcting connectivity or provider state:

   ```bash
   python -m backend.reconcile
   ```

   This appends new rows rather than rewriting history and exits 1 when a
   fail-severity finding is recorded. The Kite-vs-bhavcopy check compares recent
   NSE closes; missing/older inputs produce an informational result, never a
   fabricated match. Macro and benchmark checks use their configured cadence.
4. If ingestion itself failed, inspect `ingestion_runs`, `data_rejects`, and the
   logs, then rerun the relevant fetcher. Checkpointed `fetch_daily` resumes at
   the contiguous completed prefix; invalid rows remain quarantined rather than
   being silently discarded.

## Kite 401 / authentication expired

Kite access tokens expire daily. A 401 or `KiteAuthRequired` during a fetch is
an authentication event, not a reason to delete the database or rotate the API
secret.

1. Click **Connect Kite**, complete the Zerodha redirect login, and wait for the
   callback to store the new daily session in the OS keyring.
2. If Connect is unavailable, check non-secret state and configuration:

   ```bash
   python -m backend.kite_auth status
   ```

   Confirm `.env` has `KITE_API_KEY` and `MARKET_DATA_PROVIDER=kite`. If
   `configured` is false, run `python -m backend.kite_auth set-secret` once and
   ensure the same OS user/keyring is available to the app. Keyring-unavailable
   errors must be fixed at the OS keyring level; do not work around them by
   putting secrets in `.env`.
3. To clear only a stale session, use `python -m backend.kite_auth logout`
   (the long-lived API secret is retained), then Connect Kite again.
4. Rerun the interrupted command, for example
   `python -m backend.fetch_daily --provider kite`. Authentication failures abort
   the pull; the checkpoint resumes after reauthentication. Connect once per
   trading day to prevent recurrence.

## Macro or benchmark data is stale

1. Check the latest `macro_observations` / `benchmark_observations` freshness in
   **System**, then run the source suite:

   ```bash
   python -m backend.sources.sync_all
   ```

2. Read every source row in the output. FRED is skipped without `FRED_API_KEY`;
   MoSPI/OGD is skipped without `OGD_API_KEY`. Add the relevant non-secret
   public API key to `.env` if you want those sources. RBI, international,
   MoSPI/OGD and NSE sources fail soft per series/dataset when offline; a
   `partial` result or a listed skip explains missing coverage and is not fresh
   data.
3. After fixing keys/network/publication delays, rerun `sync_all` and then
   `python -m backend.reconcile`. `sync_all` already runs reconciliation too;
   a separate reconcile is useful when comparing a later retry. Do not replace
   missing observations with zeros or copied-forward values.

## Scheduler missed runs

1. Confirm the FastAPI sidecar was running and `SCHEDULER_ENABLED=true`. Cron
   runs only while that process is alive. **System** and
   `GET /api/v1/jobs` show registered jobs, next runs and the latest audit row.
2. Check the append-only `scheduled_job_runs` table (also exported as
   `scheduled_job_runs.json`) for `scheduled_for`, start/finish timestamps,
   status, and detail. Manual runs have no scheduled occurrence; overlapping
   manual/scheduled execution is prevented by per-job locks.
3. On startup, each established job catches up **only its latest missed cron
   occurrence**, coalescing an outage rather than replaying every occurrence.
   A fresh install with no scheduled history intentionally performs no catch-up.
   Successful catch-ups are marked `missed-catchup`; exceptions are `failed`.
   Holiday skips and source partial results remain visible in detail/history.
4. To rerun immediately, use `POST /api/v1/jobs/{job_id}/run` with one of
   `kite-auth-check`, `eod-pull`, `macro-sync`, `backup`, or `data-quality`.
   The response is 202 when accepted, 404 for an unknown id, and 409 if already
   running. Alternatively rerun the corresponding Python module manually. Do
   not expect a backlog of every missed occurrence to be reconstructed.

## Restore from backup

Snapshots are complete DuckDB exports in timestamped Parquet directories under
`<BAZZAR_DATA_DIR>/backups/`; retention keeps the last 14 daily snapshots plus
one per month for the last 12 months.

1. Stop the app/API and all fetch/scheduler commands so no process has the
   database open. List available immutable snapshots:

   ```bash
   python -m backend.backup list
   ```

2. Restore into a **new** DuckDB file. The command refuses to overwrite an
   existing file and prints per-table row counts for validation:

   ```bash
   python -m backend.backup restore data/backups/YYYYMMDD_HHMMSS --db data/restored/bazzar.duckdb
   ```

3. Validate readiness and representative table counts against the restored
   file before cutover. You can launch with `BAZZAR_DATA_DIR` pointing at
   `data/restored` to test without touching the live file. Once validated, stop
   all writers again, move the current `bazzar.duckdb` aside as an extra safety
   copy, place the restored file at the configured database path, and restart.
   Check `/health/ready`, System freshness, and recent audit rows.

To create an additional pre-maintenance snapshot, run
`python -m backend.backup create`. Keep backups on separate storage for real
disaster recovery; snapshots contain market/user data and must be protected,
but Kite keyring secrets are not part of the DuckDB export.

## Where are the logs?

Backend JSON-lines logs are at `<BAZZAR_DATA_DIR>/logs/bazzar.log`; development
defaults to `./data/logs/bazzar.log`. Packaged runs default to the installed
payload's `data/` directory unless `BAZZAR_DATA_DIR` is set to a persistent,
writable location. Set that variable explicitly for predictable upgrades and
support.

The active file rotates at 5 MB with five backups (`bazzar.log.1` through
`.5`), approximately 30 MB total. Console output is also redacted. `LOG_LEVEL`
controls verbosity. Logs can still contain symbols and local paths; credential
patterns and known exact secrets are scrubbed, but review files before sharing.

## Export diagnostics

Open **System → Export diagnostics** to download a ZIP through the authenticated
local API. It contains `status.json`, liveness/readiness/data health, applied
schema migrations, the latest 100 scheduler and data-quality rows, and bounded
tails (up to 1 MB / 2,000 lines each) of recognized rotated logs.

The export never includes `.env`, keyring contents, or a database export. It
performs another redaction pass and caps log size, but may still contain market
symbols and filesystem paths. Review the ZIP before attaching it to a report;
include the observed time, expected versus actual data, and recent commands.
The corresponding authenticated endpoint is `GET /api/v1/system/diagnostics`.
