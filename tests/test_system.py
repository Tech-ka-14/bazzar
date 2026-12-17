"""P11-A system status, redacted diagnostics, and bounded log handling."""

from __future__ import annotations

import datetime as dt
import io
import json
import logging
import zipfile

import pytest
from fastapi.testclient import TestClient

from backend import kite_auth
from backend.db import get_connection, get_db_path
from backend.scheduler import record_run
from backend.settings import get_settings


@pytest.fixture()
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    monkeypatch.delenv("BAZZAR_API_TOKEN", raising=False)
    get_settings.cache_clear()
    monkeypatch.setattr(
        kite_auth,
        "auth_status",
        lambda api_key="": {
            "configured": False,
            "api_key_set": bool(api_key),
            "authenticated": False,
            "user": None,
            "login_time": None,
            "expires_hint": "Kite access tokens expire daily (next trading morning).",
        },
    )
    from backend.server import app

    with TestClient(app) as client:
        yield client, tmp_path
    get_settings.cache_clear()


def test_status_empty_database_has_real_nonsecret_shape(api):
    client, _ = api
    response = client.get("/api/v1/system/status")
    assert response.status_code == 200
    body = response.json()
    assert set(body) == {
        "db_size_bytes",
        "db_path_redacted",
        "jobs",
        "data_freshness",
        "provider",
        "scheduler_enabled",
        "asOf",
    }
    assert body["db_path_redacted"] == "bazzar.duckdb"
    assert body["db_size_bytes"] > 0
    assert body["data_freshness"] == []
    assert len(body["jobs"]) == 5
    assert all(job["next_run"] is None and job["last_run"] is None for job in body["jobs"])
    assert body["provider"] == {
        "name": "openalgo",
        "kite": {
            "configured": False,
            "api_key_set": False,
            "authenticated": False,
            "user": None,
            "login_time": None,
            "expires_hint": "Kite access tokens expire daily (next trading morning).",
        },
    }
    assert body["scheduler_enabled"] is False
    assert "access_token" not in response.text


def test_status_seeded_observations_and_last_job_run(api):
    client, _ = api
    with get_connection() as con:
        con.execute(
            "INSERT INTO daily_ohlcv VALUES ('INFY', 'NSE', '2026-10-09', 10, 12, 9, 11, 100)"
        )
        con.execute("INSERT INTO macro_observations VALUES ('cpi_inflation', '2026-09', 5.5)")
    started = dt.datetime(2026, 10, 12, 12, tzinfo=dt.UTC)
    record_run(
        job_id="backup",
        scheduled_for=None,
        started_at=started,
        finished_at=started + dt.timedelta(seconds=2),
        status="success",
        detail="offline test backup",
    )
    body = client.get("/api/v1/system/status").json()
    freshness = {row["table"]: row for row in body["data_freshness"]}
    assert freshness["daily_ohlcv"] == {
        "table": "daily_ohlcv",
        "latest_date": "2026-10-09",
        "latest_period": None,
        "rows": 1,
    }
    assert freshness["macro_observations"]["latest_period"] == "2026-09"
    backup = next(job for job in body["jobs"] if job["id"] == "backup")
    assert backup["last_run"]["status"] == "success"
    assert backup["last_run"]["started_at"].startswith("2026-10-12T12:00:00")
    assert backup["last_run"]["detail"] == "offline test backup"


def test_status_also_available_on_deprecated_alias(api):
    client, _ = api
    assert client.get("/api/system/status").status_code == 200


def test_diagnostics_zip_contents_health_and_audit_tails(api):
    client, _ = api
    started = dt.datetime(2026, 10, 12, 12, tzinfo=dt.UTC)
    record_run(
        job_id="backup",
        scheduled_for=None,
        started_at=started,
        finished_at=started,
        status="success",
        detail="completed",
    )
    with get_connection() as con:
        con.execute(
            "INSERT INTO data_quality (check_name, target, severity, message)"
            " VALUES ('offline_test', 'daily_ohlcv', 'info', 'seeded')"
        )
    response = client.get("/api/v1/system/diagnostics")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/zip")
    assert response.headers["content-disposition"].startswith(
        'attachment; filename="bazzar-diagnostics-'
    )
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert {
            "status.json",
            "health.json",
            "schema_migrations.json",
            "scheduled_job_runs.json",
            "data_quality.json",
        } <= set(archive.namelist())
        status = json.loads(archive.read("status.json"))
        health = json.loads(archive.read("health.json"))
        migrations = json.loads(archive.read("schema_migrations.json"))
        runs = json.loads(archive.read("scheduled_job_runs.json"))
        quality = json.loads(archive.read("data_quality.json"))
    assert status["db_path_redacted"] == get_db_path().name
    assert set(health) == {"liveness", "readiness", "data"}
    assert health["liveness"]["ok"] is True
    assert health["readiness"]["status"] == "ready"
    assert health["data"]["status"] == "green"
    assert migrations and all(row["applied_at"] for row in migrations)
    assert runs[-1]["detail"] == "completed"
    assert quality[-1]["check_name"] == "offline_test"


def test_diagnostics_redacts_keyring_tokens_and_never_includes_env(api, monkeypatch):
    client, data_dir = api
    access_token = "p11a-FAKE-ACCESS-TOKEN-9f37c2"
    api_secret = "p11a-FAKE-KEYRING-SECRET-81bd60"
    bearer = "p11a-FAKE-AUTHORIZATION-VALUE-17ca"
    monkeypatch.setattr(kite_auth, "get_access_token", lambda: access_token)
    monkeypatch.setattr(kite_auth, "get_api_secret", lambda: api_secret)
    log_dir = data_dir / "logs"
    log_dir.mkdir(exist_ok=True)
    (log_dir / "bazzar.log").write_text(
        f"raw keyring value: {access_token}\n"
        f'{{"access_token":"another-fake-token", "event":"test"}}\n'
        f"Authorization: Bearer {bearer}\n",
        encoding="utf-8",
    )
    (log_dir / "bazzar.log.1").write_text(f"api_secret={api_secret}\n", encoding="utf-8")
    (data_dir / ".env").write_text(f"KITE_API_SECRET={api_secret}\n", encoding="utf-8")
    with get_connection() as con:
        con.execute(
            "INSERT INTO data_quality (check_name, target, severity, message, details)"
            " VALUES ('secret_test', '-', 'warn', ?, ?)",
            (f"request failed with access_token={access_token}", '{"api_secret":"db-fake"}'),
        )
    response = client.get("/api/v1/system/diagnostics")
    assert response.status_code == 200
    for secret in (access_token, api_secret, bearer, "another-fake-token", "db-fake"):
        assert secret.encode() not in response.content
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert "logs/bazzar.log" in archive.namelist()
        assert "logs/bazzar.log.1" in archive.namelist()
        assert not any(".env" in name for name in archive.namelist())
        combined = b"\n".join(archive.read(name) for name in archive.namelist())
    assert b"[REDACTED]" in combined


def test_diagnostics_has_no_log_entries_before_logging_exists(api):
    client, _ = api
    response = client.get("/api/v1/system/diagnostics")
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert not any(name.startswith("logs/") for name in archive.namelist())


def test_system_endpoints_require_bearer_token(tmp_path, monkeypatch):
    monkeypatch.setenv("BAZZAR_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("BAZZAR_API_TOKEN", "p11a-test-auth-token")
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    monkeypatch.setattr(
        kite_auth,
        "auth_status",
        lambda api_key="": {
            "configured": False,
            "api_key_set": False,
            "authenticated": False,
            "user": None,
            "login_time": None,
            "expires_hint": "unavailable",
        },
    )
    from backend.server import app

    with TestClient(app) as client:
        for path in ("/api/v1/system/status", "/api/v1/system/diagnostics"):
            assert client.get(path).status_code == 401
            assert (
                client.get(
                    path, headers={"Authorization": "Bearer p11a-test-auth-token"}
                ).status_code
                == 200
            )
    get_settings.cache_clear()


def test_logging_rotation_is_idempotent_and_redacts(tmp_path, monkeypatch):
    from backend import logging_config

    root = logging.getLogger()
    original_handlers = root.handlers[:]
    original_configured = logging_config._configured
    monkeypatch.setattr(logging_config, "_configured", False)
    try:
        logging_config.configure_logging(log_dir=tmp_path)
        logging_config.configure_logging(log_dir=tmp_path)
        handlers = [
            handler
            for handler in root.handlers
            if isinstance(handler, logging.handlers.RotatingFileHandler)
        ]
        assert len(handlers) == 1
        assert handlers[0].maxBytes == 5_000_000
        assert handlers[0].backupCount == 5
        logging.getLogger("p11a-test").info("Authorization: Bearer fake-log-secret")
        for handler in root.handlers:
            handler.flush()
        text = (tmp_path / "bazzar.log").read_text(encoding="utf-8")
        assert "fake-log-secret" not in text
        assert "Authorization: Bearer [REDACTED]" in text
        escaped = r'{"event":"{\"access_token\":\"escaped-log-secret\"}"}'
        clean = logging_config.redact_text(escaped)
        assert "escaped-log-secret" not in clean
        assert "[REDACTED]" in clean
    finally:
        for handler in root.handlers:
            handler.close()
        root.handlers[:] = original_handlers
        monkeypatch.setattr(logging_config, "_configured", original_configured)
