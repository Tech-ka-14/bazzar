"""Offline test defaults shared by the backend and API suites."""

from __future__ import annotations

import pytest

from backend.settings import get_settings


@pytest.fixture(autouse=True)
def disable_scheduler(monkeypatch):
    """Never start APScheduler threads unless a scheduler test opts in."""
    monkeypatch.setenv("SCHEDULER_ENABLED", "false")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
