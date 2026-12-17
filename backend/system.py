"""Single-user system status and redacted diagnostics archives (P11-A)."""

from __future__ import annotations

import datetime as dt
import io
import json
import re
import zipfile
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import duckdb

from .db import get_connection, get_db_path
from .logging_config import redact_text
from .scheduler import JOB_DEFINITIONS, SchedulerService
from .settings import Settings, get_settings

_FRESHNESS_TABLES = {
    "daily_ohlcv": ("latest_date", "SELECT MAX(date), COUNT(*) FROM daily_ohlcv"),
    "index_daily": ("latest_date", "SELECT MAX(date), COUNT(*) FROM index_daily"),
    "macro_observations": (
        "latest_period",
        "SELECT MAX(period), COUNT(*) FROM macro_observations",
    ),
    "benchmark_observations": (
        "latest_date",
        "SELECT MAX(date), COUNT(*) FROM benchmark_observations",
    ),
}
_TAIL_QUERIES = {
    "scheduled_job_runs": "SELECT * FROM scheduled_job_runs ORDER BY id DESC LIMIT ?",
    "data_quality": "SELECT * FROM data_quality ORDER BY id DESC LIMIT ?",
}
_LOG_NAME = re.compile(r"^bazzar\.log(?:\.[1-5])?$")
_LOG_BYTE_CAP = 1_000_000
_LOG_LINE_CAP = 2_000
_SENSITIVE_KEYS = re.compile(
    r"(?:authorization|access.?token|request.?token|api.?secret|api.?key|"
    r"broker.?api.?secret|bazzar.?api.?token)",
    re.IGNORECASE,
)


def _iso(value: Any) -> Any:
    if isinstance(value, (dt.date, dt.datetime)):
        return value.isoformat()
    return value


def _freshness(con: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    """Latest real observation per market/macro table; empty stores stay empty."""
    existing = {
        row[0]
        for row in con.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
        ).fetchall()
    }
    output: list[dict[str, Any]] = []
    for table, (latest_key, query) in _FRESHNESS_TABLES.items():
        if table not in existing:
            continue
        row = con.execute(query).fetchone()
        if row is None or row[1] == 0:
            continue
        output.append({"table": table, latest_key: _iso(row[0]), "rows": row[1]})
    return output


def system_status(
    scheduler: SchedulerService,
    *,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Return non-secret local status without exposing host paths or tokens."""
    from . import kite_auth

    settings = settings or get_settings()
    db_path = get_db_path()
    try:
        jobs = scheduler.rows()
    except duckdb.CatalogException:
        # A TestClient without lifespan, or a just-created empty DuckDB file,
        # has no audit table yet. Preserve the real registered job definitions.
        jobs = [
            {"id": job.id, "name": job.name, "next_run": None, "last_run": None}
            for job in JOB_DEFINITIONS
        ]
    with get_connection() as con:
        freshness = _freshness(con)
    try:
        kite = kite_auth.auth_status(settings.kite_api_key)
    except kite_auth.KeyringUnavailable:
        kite = {
            "configured": False,
            "api_key_set": bool(settings.kite_api_key),
            "authenticated": False,
            "user": None,
            "login_time": None,
            "expires_hint": "OS keyring unavailable; Kite session state is unavailable.",
        }
    return {
        "db_size_bytes": db_path.stat().st_size if db_path.exists() else 0,
        "db_path_redacted": db_path.name,
        "jobs": jobs,
        "data_freshness": freshness,
        "provider": {
            "name": settings.market_data_provider,
            "kite": kite,
        },
        "scheduler_enabled": settings.scheduler_enabled,
        "asOf": dt.datetime.now(dt.UTC).isoformat(),
    }


def _known_secrets(settings: Settings) -> tuple[str, ...]:
    """Collect exact in-memory secrets only so exports can scrub occurrences."""
    from . import kite_auth

    candidates = [
        value
        for name, value in vars(settings).items()
        if _SENSITIVE_KEYS.search(name) and isinstance(value, str)
    ]
    for getter in (kite_auth.get_api_secret, kite_auth.get_access_token):
        try:
            candidates.append(getter() or "")
        except Exception:
            # Status/export must remain available when a desktop keyring is not.
            pass
    return tuple(dict.fromkeys(value for value in candidates if value))


def _redact(value: Any, secrets: tuple[str, ...], *, key: str = "") -> Any:
    if key and _SENSITIVE_KEYS.fullmatch(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): _redact(v, secrets, key=str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_redact(item, secrets) for item in value]
    if isinstance(value, str):
        return redact_text(value, secrets)
    return _iso(value)


def _json_bytes(value: Any, secrets: tuple[str, ...]) -> bytes:
    clean = _redact(value, secrets)
    return (json.dumps(clean, indent=2, sort_keys=True, default=str) + "\n").encode("utf-8")


def _table_tail(
    con: duckdb.DuckDBPyConnection, table: str, limit: int = 100
) -> list[dict[str, Any]]:
    exists = con.execute(
        "SELECT COUNT(*) FROM information_schema.tables"
        " WHERE table_schema = 'main' AND table_name = ?",
        (table,),
    ).fetchone()
    if not exists or exists[0] == 0:
        return []
    cursor = con.execute(_TAIL_QUERIES[table], (limit,))
    names = [item[0] for item in cursor.description]
    rows = [dict(zip(names, row, strict=True)) for row in cursor.fetchall()]
    rows.reverse()
    return rows


def _migration_rows(con: duckdb.DuckDBPyConnection) -> list[dict[str, Any]]:
    exists = con.execute(
        "SELECT COUNT(*) FROM information_schema.tables"
        " WHERE table_schema = 'main' AND table_name = 'schema_migrations'"
    ).fetchone()
    if not exists or exists[0] == 0:
        return []
    rows = con.execute(
        "SELECT version, name, applied_at FROM schema_migrations ORDER BY version"
    ).fetchall()
    return [
        {"version": version, "name": name, "applied_at": _iso(applied_at)}
        for version, name, applied_at in rows
    ]


def _log_tail(path: Path, secrets: tuple[str, ...]) -> bytes:
    """Read at most 1 MB and 2,000 lines, never following arbitrary log names."""
    size = path.stat().st_size
    with path.open("rb") as handle:
        if size > _LOG_BYTE_CAP:
            handle.seek(size - _LOG_BYTE_CAP)
        raw = handle.read(_LOG_BYTE_CAP)
    text = raw.decode("utf-8", errors="replace")
    lines = text.splitlines()[-_LOG_LINE_CAP:]
    if size > _LOG_BYTE_CAP or len(text.splitlines()) > _LOG_LINE_CAP:
        lines.insert(0, "[diagnostics: earlier log content truncated]")
    return (redact_text("\n".join(lines) + "\n", secrets)).encode("utf-8")


def diagnostics_archive(
    *,
    status: dict[str, Any],
    health: dict[str, Any],
    settings: Settings | None = None,
) -> bytes:
    """Build an in-memory, size-capped ZIP; never include env/keyring files."""
    settings = settings or get_settings()
    secrets = _known_secrets(settings)
    with get_connection() as con:
        migrations = _migration_rows(con)
        job_runs = _table_tail(con, "scheduled_job_runs")
        quality = _table_tail(con, "data_quality")

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, mode="w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("status.json", _json_bytes(status, secrets))
        archive.writestr("health.json", _json_bytes(health, secrets))
        archive.writestr("schema_migrations.json", _json_bytes(migrations, secrets))
        archive.writestr("scheduled_job_runs.json", _json_bytes(job_runs, secrets))
        archive.writestr("data_quality.json", _json_bytes(quality, secrets))
        log_dir = settings.log_dir
        if log_dir.is_dir():
            for path in sorted(log_dir.iterdir()):
                if not path.is_symlink() and path.is_file() and _LOG_NAME.fullmatch(path.name):
                    archive.writestr(f"logs/{path.name}", _log_tail(path, secrets))
    return buffer.getvalue()


def iter_archive(payload: bytes) -> Iterable[bytes]:
    """Small StreamingResponse iterator (keeps route response type explicit)."""
    yield payload
