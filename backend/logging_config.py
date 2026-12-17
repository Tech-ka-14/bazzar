"""Structured logging for the Bazzar backend (structlog).

JSON-lines to a rotating file under ``<data_dir>/logs/bazzar.log`` plus a
human-readable console stream. Call ``configure_logging()`` once at process
start (server, fetchers, CLI jobs), then ``get_logger(__name__)`` anywhere.
"""

from __future__ import annotations

import logging
import logging.handlers
import re
from pathlib import Path

import structlog

_configured = False

# Defence in depth: application loggers normally emit non-secret fields, but
# exception text and third-party messages can still contain credentials. Keep
# the same scrubber available to diagnostics exports.
_SECRET_KEY = (
    r"authorization|access[_ -]?token|request[_ -]?token|api[_ -]?secret|"
    r"broker[_ -]?api[_ -]?secret|bazzar[_ -]?api[_ -]?token"
)
_SECRET_PATTERNS = (
    re.compile(
        rf"(?i)((?:{_SECRET_KEY})(?:\\\\?[\"'])?\s*[:=]\s*"
        r"(?:\\\\?[\"'])?(?:bearer\s+)?)"
        r"[^\s,;\\\\\"'}&]+"
    ),
)


def redact_text(value: str, secrets: tuple[str, ...] = ()) -> str:
    """Redact common credential assignments and any supplied exact secrets."""
    redacted = value
    for secret in secrets:
        if secret:
            redacted = redacted.replace(secret, "[REDACTED]")
    for pattern in _SECRET_PATTERNS:
        redacted = pattern.sub(r"\1[REDACTED]", redacted)
    return redacted


class RedactingFormatter(logging.Formatter):
    """Also scrub exception tracebacks appended after the log message."""

    def format(self, record: logging.LogRecord) -> str:
        return redact_text(super().format(record))


class RedactionFilter(logging.Filter):
    """Scrub credentials from both structured and third-party log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = redact_text(record.getMessage())
        record.args = ()
        return True


def configure_logging(log_dir: Path | None = None, level: str = "INFO") -> None:
    """Configure stdlib + structlog. Idempotent."""
    global _configured
    if _configured:
        return
    _configured = True

    from .settings import get_settings

    settings = get_settings()
    log_dir = log_dir or settings.log_dir
    log_dir.mkdir(parents=True, exist_ok=True)

    numeric_level = getattr(logging, level.upper(), logging.INFO)

    file_handler = logging.handlers.RotatingFileHandler(
        log_dir / "bazzar.log", maxBytes=5_000_000, backupCount=5, encoding="utf-8"
    )
    file_handler.setFormatter(RedactingFormatter("%(message)s"))
    file_handler.addFilter(RedactionFilter())

    console = logging.StreamHandler()
    console.setFormatter(RedactingFormatter("%(message)s"))
    console.addFilter(RedactionFilter())

    root = logging.getLogger()
    root.setLevel(numeric_level)
    root.handlers.clear()
    root.addHandler(file_handler)
    root.addHandler(console)

    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(numeric_level),
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    """Get a structured logger. Safe to call before configure_logging()."""
    if not _configured:
        configure_logging()
    return structlog.get_logger(name)
