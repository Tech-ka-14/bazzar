"""P10-A scheduler, DuckDB catch-up, and jobs API tests (all offline)."""

from __future__ import annotations

import datetime as dt
import threading
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from backend import scheduler
from backend.db import get_connection, initialize_database
from backend.scheduler import JOB_DEFINITIONS, SchedulerService
from backend.settings import get_settings

IST = scheduler.IST
UTC = dt.UTC


@pytest.fixture()
def fresh_db(tmp_path, monkeypatch):
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    initialize_database()
    yield tmp_path
    get_settings.cache_clear()


def _seed_scheduled(job_id: str, occurrence: dt.datetime) -> None:
    scheduler.record_run(
        job_id=job_id,
        scheduled_for=occurrence,
        started_at=occurrence,
        finished_at=occurrence + dt.timedelta(seconds=1),
        status="success",
        detail="previous run",
    )


def _wait_for_runs(count: int, timeout: float = 5.0) -> list[tuple]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        con = get_connection()
        try:
            rows = con.execute(
                "SELECT job_id, status, scheduled_for, detail FROM scheduled_job_runs ORDER BY id"
            ).fetchall()
        finally:
            con.close()
        if len(rows) >= count:
            return rows
        time.sleep(0.01)
    pytest.fail(f"timed out waiting for {count} audit rows; got {len(rows)}")


def test_registers_all_five_jobs_on_ist_cron(fresh_db):
    service = SchedulerService()
    service.start(now=dt.datetime(2026, 10, 12, 12, tzinfo=IST))
    try:
        jobs = {job.id: job for job in service.scheduler.get_jobs()}
        assert set(jobs) == {definition.id for definition in JOB_DEFINITIONS}
        assert len(jobs) == 5
        assert (
            str(jobs["eod-pull"].trigger) == "cron[day_of_week='mon-fri', hour='18', minute='30']"
        )
        assert str(jobs["data-quality"].trigger) == "cron[day_of_week='sun', hour='20', minute='0']"
        assert all(job.next_run_time.tzinfo is not None for job in jobs.values())
    finally:
        service.stop()
    assert not service.started


def test_fresh_install_has_no_catchup_storm(fresh_db):
    service = SchedulerService()
    started: list[str] = []
    service._start_thread = lambda job_id, **kwargs: started.append(job_id)  # type: ignore[method-assign]
    service.start(now=dt.datetime(2026, 10, 12, 21, tzinfo=IST))
    try:
        assert started == []
        assert len(service.scheduler.get_jobs()) == 5
    finally:
        service.stop()


def test_three_day_outage_runs_one_coalesced_catchup_per_job(fresh_db, monkeypatch):
    """Friday→Monday outage: daily jobs coalesce to Monday; weekly to Sunday."""
    now = dt.datetime(2026, 10, 12, 21, tzinfo=IST)
    previous = {
        "kite-auth-check": dt.datetime(2026, 10, 9, 8, 0, tzinfo=IST),
        "eod-pull": dt.datetime(2026, 10, 9, 18, 30, tzinfo=IST),
        "macro-sync": dt.datetime(2026, 10, 9, 19, 0, tzinfo=IST),
        "backup": dt.datetime(2026, 10, 9, 19, 30, tzinfo=IST),
        # The weekly job's prior valid occurrence precedes this outage.
        "data-quality": dt.datetime(2026, 10, 4, 20, 0, tzinfo=IST),
    }
    for job_id, occurrence in previous.items():
        _seed_scheduled(job_id, occurrence)

    calls: list[str] = []

    def fake_action(job_id: str):
        def run(occurrence: dt.datetime) -> str:
            calls.append(job_id)
            return f"offline {job_id}"

        return run

    definitions = tuple(replace(item, action=fake_action(item.id)) for item in JOB_DEFINITIONS)
    monkeypatch.setattr(scheduler, "JOB_DEFINITIONS", definitions)
    monkeypatch.setattr(scheduler, "DEFINITIONS_BY_ID", {item.id: item for item in definitions})
    service = SchedulerService()
    service.start(now=now)
    try:
        rows = _wait_for_runs(10)
        catchups = [row for row in rows if row[1] == "missed-catchup"]
        assert len(catchups) == 5
        assert {row[0] for row in catchups} == set(previous)
        assert sorted(calls) == sorted(previous)
        # Latest missed occurrence only, not one execution for Saturday/Sunday.
        assert len(calls) == len(set(calls)) == 5
        expected = {
            "kite-auth-check": dt.datetime(2026, 10, 12, 8, 0, tzinfo=IST),
            "eod-pull": dt.datetime(2026, 10, 12, 18, 30, tzinfo=IST),
            "macro-sync": dt.datetime(2026, 10, 12, 19, 0, tzinfo=IST),
            "backup": dt.datetime(2026, 10, 12, 19, 30, tzinfo=IST),
            "data-quality": dt.datetime(2026, 10, 11, 20, 0, tzinfo=IST),
        }
        for job_id, _, scheduled_for, detail in catchups:
            assert scheduled_for == expected[job_id].astimezone(UTC).replace(tzinfo=None)
            assert "catch-up for" in detail
        # Once the latest occurrence is audited, another boot has nothing due;
        # APScheduler still has the ordinary future cron registrations.
        con = get_connection()
        try:
            assert scheduler.latest_missed_occurrences(con, now) == {}
        finally:
            con.close()
        assert len(service.scheduler.get_jobs()) == 5
        assert all(job.next_run_time is not None for job in service.scheduler.get_jobs())
    finally:
        service.stop()


def test_job_exception_writes_failed_audit_and_scheduler_survives(fresh_db, monkeypatch):
    from backend import kite_auth

    def explode(api_key: str = ""):
        raise RuntimeError("offline test failure")

    monkeypatch.setattr(kite_auth, "auth_status", explode)
    service = SchedulerService()
    service.start(now=dt.datetime(2026, 10, 12, 12, tzinfo=IST))
    try:
        occurrence = dt.datetime(2026, 10, 12, 8, tzinfo=IST)
        service._acquire_and_run("kite-auth-check", scheduled_for=occurrence, catchup=False)
        assert service.started
        assert service.scheduler.running
        rows = _wait_for_runs(1)
        assert rows[0][0:2] == ("kite-auth-check", "failed")
        assert "RuntimeError: offline test failure" in rows[0][3]
    finally:
        service.stop()


def test_eod_pull_skips_trading_holiday_with_audit_note(fresh_db, monkeypatch):
    from backend import fetch_daily, fetch_indices

    def must_not_run(*args, **kwargs):
        pytest.fail("fetcher called on a known NSE trading holiday")

    monkeypatch.setattr(fetch_daily, "run", must_not_run)
    monkeypatch.setattr(fetch_indices, "run", must_not_run)
    occurrence = dt.datetime(2026, 10, 2, 18, 30, tzinfo=IST)  # Gandhi Jayanti, Friday
    service = SchedulerService()
    service._acquire_and_run("eod-pull", scheduled_for=occurrence, catchup=False)
    rows = _wait_for_runs(1)
    assert rows[0][0:2] == ("eod-pull", "success")
    assert "skipped 2026-10-02" in rows[0][3]
    assert "Mahatma Gandhi Jayanti" in rows[0][3]


def test_unauthenticated_kite_check_records_data_quality_warning(fresh_db, monkeypatch):
    from backend import kite_auth

    monkeypatch.setattr(
        kite_auth,
        "auth_status",
        lambda api_key="": {
            "configured": False,
            "api_key_set": False,
            "authenticated": False,
        },
    )
    outcome = scheduler._kite_auth_check(dt.datetime.now(IST))
    assert "not authenticated" in outcome
    con = get_connection()
    try:
        row = con.execute(
            "SELECT check_name, severity FROM data_quality WHERE check_name = 'scheduler_kite_auth'"
        ).fetchone()
    finally:
        con.close()
    assert row == ("scheduler_kite_auth", "warn")


@pytest.fixture()
def api(fresh_db):
    from backend.server import app

    with TestClient(app) as client:
        yield client, app


def test_jobs_api_list_shape_alias_and_disabled_scheduler(api):
    client, app = api
    service = app.state.job_scheduler
    assert not service.started
    assert service.scheduler.get_jobs() == []
    for path in ("/api/v1/jobs", "/api/jobs"):
        response = client.get(path)
        assert response.status_code == 200
        body = response.json()
        assert len(body) == 5
        assert {row["id"] for row in body} == set(scheduler.DEFINITIONS_BY_ID)
        assert all(set(row) == {"id", "name", "next_run", "last_run"} for row in body)
        assert all(row["next_run"] is None and row["last_run"] is None for row in body)

    started = dt.datetime(2026, 10, 12, 13, tzinfo=UTC)
    scheduler.record_run(
        job_id="backup",
        scheduled_for=dt.datetime(2026, 10, 12, 19, 30, tzinfo=IST),
        started_at=started,
        finished_at=started + dt.timedelta(seconds=2),
        status="success",
        detail="snapshot complete",
    )
    last = client.get("/api/v1/jobs").json()[3]["last_run"]
    assert last == {
        "status": "success",
        "started_at": "2026-10-12T13:00:00Z",
        "finished_at": "2026-10-12T13:00:02Z",
        "detail": "snapshot complete",
    }


def test_manual_trigger_202_404_409_and_audit(api, monkeypatch):
    client, app = api
    unknown = client.post("/api/v1/jobs/not-a-job/run")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "not_found"

    entered = threading.Event()
    release = threading.Event()

    def blocking_action(occurrence: dt.datetime) -> str:
        entered.set()
        assert release.wait(5)
        return "manual complete"

    original = scheduler.DEFINITIONS_BY_ID["backup"]
    monkeypatch.setitem(
        scheduler.DEFINITIONS_BY_ID,
        "backup",
        replace(original, action=blocking_action),
    )
    try:
        for index, path in enumerate(("/api/v1/jobs/backup/run", "/api/jobs/backup/run"), 1):
            entered.clear()
            release.clear()
            response = client.post(path)
            assert response.status_code == 202
            assert response.json() == {"status": "triggered", "job_id": "backup"}
            assert entered.wait(5)
            conflict = client.post("/api/v1/jobs/backup/run")
            assert conflict.status_code == 409
            assert conflict.json()["error"]["code"] == "conflict"
            release.set()
            _wait_for_runs(index)
    finally:
        release.set()
    rows = _wait_for_runs(2)
    assert all(row[0] == "backup" and row[1] == "success" for row in rows)
    assert all(row[2] is None for row in rows)  # manual runs do not move cron history


def test_jobs_api_uses_bearer_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BAZZAR_API_TOKEN", "scheduler-test-token")
    get_settings.cache_clear()
    from backend.server import app

    with TestClient(app) as client:
        assert client.get("/api/v1/jobs").status_code == 401
        assert client.post("/api/v1/jobs/backup/run").status_code == 401
        response = client.get(
            "/api/v1/jobs", headers={"Authorization": "Bearer scheduler-test-token"}
        )
        assert response.status_code == 200


def test_migration_defines_append_only_job_audit(fresh_db):
    con = get_connection(read_only=True)
    try:
        columns = con.execute(
            "SELECT column_name FROM information_schema.columns"
            " WHERE table_name = 'scheduled_job_runs'"
        ).fetchall()
        sequences = con.execute(
            "SELECT sequence_name FROM duckdb_sequences()"
            " WHERE sequence_name = 'scheduled_job_runs_id_seq'"
        ).fetchall()
    finally:
        con.close()
    assert {row[0] for row in columns} == {
        "id",
        "job_id",
        "scheduled_for",
        "started_at",
        "finished_at",
        "status",
        "detail",
    }
    assert sequences == [("scheduled_job_runs_id_seq",)]
