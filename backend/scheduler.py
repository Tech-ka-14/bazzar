"""APScheduler sidecar jobs with DuckDB-only audit and boot catch-up.

The in-memory :class:`BackgroundScheduler` owns cron dispatch; DuckDB owns the
append-only ``scheduled_job_runs`` audit.  This deliberately does **not** use
APScheduler's SQLAlchemyJobStore: that would add SQLite/another database and
violate SPEC's "DuckDB is the only store" rule.

Fresh installs establish a schedule baseline without running catch-ups.  Once
a job has at least one row with a non-null ``scheduled_for``, boot compares its
latest scheduled occurrence with the cron trigger.  If occurrences are
overdue, only the latest is run, exactly once, and a successful catch-up is
recorded as ``missed-catchup``.  Manual runs have ``scheduled_for = NULL`` and
therefore never affect this calculation.

Every execution opens and closes its own DuckDB connections through
``get_connection()``.  No connection is shared with APScheduler worker threads
or FastAPI requests.  Per-job non-blocking locks also cover manual runs.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal
from zoneinfo import ZoneInfo

import duckdb
from apscheduler.jobstores.memory import MemoryJobStore
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from .db import get_connection
from .logging_config import get_logger

logger = get_logger("scheduler")
IST = ZoneInfo("Asia/Kolkata")
UTC = dt.UTC

JobStatus = Literal["success", "partial", "failed", "missed-catchup"]


@dataclass(frozen=True)
class JobOutcome:
    """Successful job result; ``partial`` records degraded source results."""

    status: Literal["success", "partial"] = "success"
    detail: str | None = None


@dataclass(frozen=True)
class JobDefinition:
    id: str
    name: str
    trigger: CronTrigger
    action: Callable[[dt.datetime], JobOutcome | str | None]


class UnknownJobError(LookupError):
    """The requested id is not one of the five registered scheduler jobs."""


class JobAlreadyRunningError(RuntimeError):
    """A manual or scheduled invocation already holds this job's lock."""


def _as_utc(value: dt.datetime) -> dt.datetime:
    """Interpret naive audit timestamps as UTC; normalize aware values."""
    if value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value.astimezone(UTC)


def _utc_now() -> dt.datetime:
    return dt.datetime.now(UTC)


def _naive_utc(value: dt.datetime) -> dt.datetime:
    return _as_utc(value).replace(tzinfo=None)


def _eod_pull(occurrence: dt.datetime) -> JobOutcome:
    """Run the exact fetcher entry points used by the two daily CLIs."""
    from . import fetch_daily, fetch_indices
    from .calendar import holiday_name, is_trading_day

    day = occurrence.astimezone(IST).date()
    con = get_connection()
    try:
        trading = is_trading_day(con, day)
        holiday = holiday_name(con, day)
    finally:
        con.close()
    if trading is False:
        note = f"skipped {day.isoformat()}: NSE trading holiday"
        if holiday:
            note += f" ({holiday})"
        logger.info("scheduled EOD pull skipped", date=day.isoformat(), holiday=holiday)
        return JobOutcome(detail=note)

    # UNKNOWN (None) deliberately does not block a pull outside calendar
    # coverage, matching the validators' established calendar semantics.
    start = fetch_daily.default_start()
    end = day.isoformat()
    daily_code = fetch_daily.run(start, end)
    indices_code = fetch_indices.run(start, end)
    detail = f"fetch_daily exit={daily_code}; fetch_indices exit={indices_code}"
    if daily_code or indices_code:
        return JobOutcome(status="partial", detail=detail)
    return JobOutcome(detail=detail)


def _kite_auth_check(occurrence: dt.datetime) -> str:
    from . import kite_auth, reconcile
    from .settings import get_settings

    state = kite_auth.auth_status(get_settings().kite_api_key)
    if state["authenticated"]:
        return "Kite session authenticated"
    message = "Kite session is not authenticated; reconnect before the EOD pull"
    con = get_connection()
    try:
        reconcile.record_check(
            con,
            "scheduler_kite_auth",
            "kite",
            reconcile.SEVERITY_WARN,
            message,
            details={"configured": state["configured"], "api_key_set": state["api_key_set"]},
        )
    finally:
        con.close()
    logger.warning("scheduled Kite auth check failed", configured=state["configured"])
    return message


def _macro_sync(occurrence: dt.datetime) -> JobOutcome:
    from .sources import sync_all

    con = get_connection()
    try:
        results, reconcile_summary, hard_failure = sync_all.run(con)
    finally:
        con.close()
    detail = json.dumps(
        {
            "sources": [{"source": row["source"], "status": row["status"]} for row in results],
            "reconcile": (
                {key: value for key, value in reconcile_summary.items() if key != "rows"}
                if reconcile_summary
                else None
            ),
        },
        sort_keys=True,
        default=str,
    )
    if hard_failure:
        raise RuntimeError(f"macro sync hard failure: {detail}")
    status: Literal["success", "partial"] = (
        "partial" if any(row["status"] == "partial" for row in results) else "success"
    )
    return JobOutcome(status=status, detail=detail)


def _backup(occurrence: dt.datetime) -> str:
    from .backup import create_backup

    con = get_connection()
    try:
        path = create_backup(con)
    finally:
        con.close()
    return f"backup created: {path}"


def _data_quality(occurrence: dt.datetime) -> str:
    from . import reconcile

    con = get_connection()
    try:
        summary = reconcile.run_all(con)
    finally:
        con.close()
    return json.dumps(
        {key: value for key, value in summary.items() if key != "rows"},
        sort_keys=True,
        default=str,
    )


def _cron(*, hour: int, minute: int, day_of_week: str | None = None) -> CronTrigger:
    return CronTrigger(
        hour=hour,
        minute=minute,
        day_of_week=day_of_week,
        timezone=IST,
    )


# This is the single registration table used by both normal dispatch and
# catch-up.  Keep ids stable: they are API paths and DuckDB audit keys.
JOB_DEFINITIONS: tuple[JobDefinition, ...] = (
    JobDefinition(
        "kite-auth-check", "Kite authentication check", _cron(hour=8, minute=0), _kite_auth_check
    ),
    JobDefinition(
        "eod-pull",
        "Weekday end-of-day market data pull",
        _cron(hour=18, minute=30, day_of_week="mon-fri"),
        _eod_pull,
    ),
    JobDefinition("macro-sync", "Macro and open-data sync", _cron(hour=19, minute=0), _macro_sync),
    JobDefinition("backup", "DuckDB parquet backup", _cron(hour=19, minute=30), _backup),
    JobDefinition(
        "data-quality",
        "Weekly data-quality reconciliation",
        _cron(hour=20, minute=0, day_of_week="sun"),
        _data_quality,
    ),
)
DEFINITIONS_BY_ID = {definition.id: definition for definition in JOB_DEFINITIONS}


def record_run(
    *,
    job_id: str,
    scheduled_for: dt.datetime | None,
    started_at: dt.datetime,
    finished_at: dt.datetime,
    status: JobStatus,
    detail: str | None,
) -> None:
    """Append one immutable execution row; never update an earlier run."""
    con = get_connection()
    try:
        con.execute(
            "INSERT INTO scheduled_job_runs"
            " (job_id, scheduled_for, started_at, finished_at, status, detail)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                job_id,
                _naive_utc(scheduled_for) if scheduled_for is not None else None,
                _naive_utc(started_at),
                _naive_utc(finished_at),
                status,
                detail,
            ),
        )
    finally:
        con.close()


def latest_missed_occurrences(
    con: duckdb.DuckDBPyConnection, now: dt.datetime
) -> dict[str, dt.datetime]:
    """Return at most the latest overdue cron occurrence per established job.

    Jobs without scheduled history are intentionally absent (fresh-install
    behavior).  Iteration is bounded by the elapsed outage and each job's cron,
    rather than executing every missed occurrence.
    """
    rows = con.execute(
        "SELECT job_id, MAX(scheduled_for) FROM scheduled_job_runs"
        " WHERE scheduled_for IS NOT NULL GROUP BY job_id"
    ).fetchall()
    last_scheduled = {job_id: _as_utc(value) for job_id, value in rows}
    current = _as_utc(now)
    missed: dict[str, dt.datetime] = {}
    for definition in JOB_DEFINITIONS:
        previous = last_scheduled.get(definition.id)
        if previous is None:
            continue
        cursor = previous
        latest: dt.datetime | None = None
        while True:
            following = definition.trigger.get_next_fire_time(cursor, cursor)
            if following is None or _as_utc(following) > current:
                break
            latest = following
            cursor = following
        if latest is not None:
            missed[definition.id] = latest
    return missed


class SchedulerService:
    """Own one in-memory APScheduler and the five per-job execution locks."""

    def __init__(self, *, clock: Callable[[], dt.datetime] = _utc_now) -> None:
        self.clock = clock
        self.scheduler = BackgroundScheduler(
            timezone=IST,
            jobstores={"default": MemoryJobStore()},
        )
        self._locks = {definition.id: threading.Lock() for definition in JOB_DEFINITIONS}
        self._started = False

    @property
    def started(self) -> bool:
        return self._started and self.scheduler.running

    def _register_jobs(self) -> None:
        for definition in JOB_DEFINITIONS:
            self.scheduler.add_job(
                self._run_scheduled,
                trigger=definition.trigger,
                args=(definition.id,),
                id=definition.id,
                name=definition.name,
                replace_existing=True,
                coalesce=True,
                max_instances=1,
                misfire_grace_time=None,
            )

    def start(self, *, now: dt.datetime | None = None) -> None:
        """Start cron dispatch, then enqueue one coalesced catch-up per job."""
        if self.started:
            return
        self._register_jobs()
        current = _as_utc(now or self.clock())
        con = get_connection()
        try:
            missed = latest_missed_occurrences(con, current)
        finally:
            con.close()
        self.scheduler.start()
        self._started = True
        for job_id, occurrence in missed.items():
            self._start_thread(job_id, scheduled_for=occurrence, catchup=True)
        logger.info(
            "scheduler started",
            jobs=len(JOB_DEFINITIONS),
            catchups=list(missed),
            persistence="DuckDB scheduled_job_runs; in-memory APScheduler jobstore",
        )

    def stop(self) -> None:
        if self.scheduler.running:
            self.scheduler.shutdown(wait=False)
        self._started = False
        logger.info("scheduler stopped")

    def _run_scheduled(self, job_id: str) -> None:
        # Cron definitions are minute-granular; recording the exact minute
        # makes subsequent boot comparisons independent of worker latency.
        occurrence = _as_utc(self.clock()).astimezone(IST).replace(second=0, microsecond=0)
        try:
            self._acquire_and_run(job_id, scheduled_for=occurrence, catchup=False)
        except JobAlreadyRunningError:
            logger.warning("scheduled job skipped: already running", job_id=job_id)

    def _acquire_and_run(
        self,
        job_id: str,
        *,
        scheduled_for: dt.datetime | None,
        catchup: bool,
    ) -> None:
        lock = self._locks[job_id]
        if not lock.acquire(blocking=False):
            raise JobAlreadyRunningError(job_id)
        self._run_locked(job_id, scheduled_for=scheduled_for, catchup=catchup)

    def _start_thread(
        self,
        job_id: str,
        *,
        scheduled_for: dt.datetime | None,
        catchup: bool,
    ) -> threading.Thread:
        """Reserve the lock before returning, so a second POST reliably gets 409."""
        lock = self._locks[job_id]
        if not lock.acquire(blocking=False):
            raise JobAlreadyRunningError(job_id)
        thread = threading.Thread(
            target=self._run_reserved,
            args=(job_id, scheduled_for, catchup),
            name=f"job-{job_id}",
            daemon=True,
        )
        try:
            thread.start()
        except Exception:
            lock.release()
            raise
        return thread

    def _run_reserved(
        self,
        job_id: str,
        scheduled_for: dt.datetime | None,
        catchup: bool,
    ) -> None:
        self._run_locked(job_id, scheduled_for=scheduled_for, catchup=catchup)

    def _run_locked(
        self,
        job_id: str,
        *,
        scheduled_for: dt.datetime | None,
        catchup: bool,
    ) -> None:
        """Execute and audit without ever propagating a job exception."""
        definition = DEFINITIONS_BY_ID[job_id]
        started = _as_utc(self.clock())
        status: JobStatus
        detail: str | None
        try:
            action_at = scheduled_for or started
            result = definition.action(action_at)
            if isinstance(result, JobOutcome):
                outcome = result
            else:
                outcome = JobOutcome(detail=result)
            status = "missed-catchup" if catchup else outcome.status
            detail = outcome.detail
            if catchup:
                catchup_note = (
                    f"catch-up for {scheduled_for.isoformat() if scheduled_for else 'unknown'}"
                )
                detail = f"{catchup_note}; {detail}" if detail else catchup_note
        except Exception as exc:
            status = "failed"
            detail = f"{type(exc).__name__}: {exc}"
            logger.exception("scheduled job failed", job_id=job_id, catchup=catchup)
        finished = _as_utc(self.clock())
        try:
            record_run(
                job_id=job_id,
                scheduled_for=scheduled_for,
                started_at=started,
                finished_at=finished,
                status=status,
                detail=detail,
            )
        except Exception:
            # An audit/database failure is logged, never raised into
            # APScheduler's worker dispatch loop.
            logger.exception("could not record scheduled job audit", job_id=job_id)
        finally:
            self._locks[job_id].release()

    def trigger(self, job_id: str) -> None:
        """Start a manual run asynchronously (unknown/conflict are synchronous)."""
        if job_id not in DEFINITIONS_BY_ID:
            raise UnknownJobError(job_id)
        self._start_thread(job_id, scheduled_for=None, catchup=False)

    def rows(self) -> list[dict[str, Any]]:
        """API projection: scheduler metadata plus each job's latest audit row."""
        con = get_connection()
        try:
            result = con.execute(
                "SELECT job_id, status, started_at, finished_at, detail"
                " FROM scheduled_job_runs"
                " QUALIFY row_number() OVER (PARTITION BY job_id ORDER BY id DESC) = 1"
            ).fetchall()
        finally:
            con.close()
        latest = {row[0]: row[1:] for row in result}
        scheduled_jobs = {job.id: job for job in self.scheduler.get_jobs()} if self.started else {}
        output: list[dict[str, Any]] = []
        for definition in JOB_DEFINITIONS:
            job = scheduled_jobs.get(definition.id)
            last = latest.get(definition.id)
            last_run = None
            if last is not None:
                status, started, finished, detail = last
                last_run = {
                    "status": status,
                    "started_at": _as_utc(started),
                    "finished_at": _as_utc(finished) if finished is not None else None,
                    "detail": detail,
                }
            output.append(
                {
                    "id": definition.id,
                    "name": definition.name,
                    "next_run": job.next_run_time if job is not None else None,
                    "last_run": last_run,
                }
            )
        return output
