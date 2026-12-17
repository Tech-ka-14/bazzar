"""Pydantic response models for the Bazzar Terminal HTTP API (P5, roadmap 5.3).

Every ``response_model`` here is the *contract* the renderer relies on
(documented in SPEC.md "Local HTTP API contract"). FastAPI validates each
response against these models, so a shape regression fails loudly instead of
silently drifting the renderer contract.

Hard rule (SPEC): fields are nullable — never fabricated. When nothing has
been synced yet, numeric/date fields are ``None`` and lists are empty.
"""

from __future__ import annotations

import datetime as dt
from typing import Any

from pydantic import BaseModel, ConfigDict


class Quote(BaseModel):
    """Latest close + pointwise/percent change; all None when unsynced."""

    value: float | None = None
    change: float | None = None
    changePct: float | None = None
    asOf: str | None = None


class HomeIndex(BaseModel):
    name: str
    symbol: str
    value: float | None = None
    change: float | None = None
    changePct: float | None = None
    asOf: str | None = None


class IndexRow(BaseModel):
    symbol: str
    name: str
    exchange: str
    open: float | None = None
    high: float | None = None
    low: float | None = None
    close: float | None = None
    yearHigh: float | None = None
    yearLow: float | None = None
    asOf: str | None = None


class SearchResult(BaseModel):
    symbol: str
    name: str
    exchange: str


class QuotesResponse(BaseModel):
    symbols: dict[str, Quote | None]


class MacroSeriesItem(BaseModel):
    key: str
    title: str
    category: str
    unit: str
    frequency: str
    source: str
    sourceUrl: str | None = None
    latest: float | None = None
    period: str | None = None
    change: float | None = None


class BenchmarkSeriesItem(BaseModel):
    name: str
    latest: float | None = None
    change: float | None = None
    asOf: str | None = None


class BenchmarkGroup(BaseModel):
    key: str
    title: str
    unit: str
    series: list[BenchmarkSeriesItem]


class BenchmarksResponse(BaseModel):
    groups: list[BenchmarkGroup]


class KiteAuthStatus(BaseModel):
    """Non-secret Kite auth state (tokens/secrets never leave the keyring)."""

    configured: bool
    api_key_set: bool
    authenticated: bool
    user: str | None = None
    login_time: str | None = None
    expires_hint: str


class KiteLoginUrl(BaseModel):
    url: str


class KiteConnected(BaseModel):
    """Kite callback result; extra non-secret session metadata is passed through."""

    model_config = ConfigDict(extra="allow")

    status: str
    user_id: str | None = None
    user_name: str | None = None


class StatusResponse(BaseModel):
    status: str


class HealthResponse(BaseModel):
    """Liveness: the process is up and (when possible) the DB answers."""

    ok: bool
    db: str
    version: str


class ReadyResponse(BaseModel):
    """Readiness: DuckDB opens, migrations are at latest, data dir writable."""

    status: str
    db: str
    version: str


class DataQualityCheck(BaseModel):
    check_name: str
    target: str
    period: str | None = None
    severity: str
    message: str
    details: Any = None
    created_at: str


class HealthDataResponse(BaseModel):
    status: str
    checks: list[DataQualityCheck]
    summary: dict[str, int]
    asOf: str


class IngestionMetaResponse(BaseModel):
    freshness: Any
    recent_runs: Any


# --- P10-A scheduler (roadmap 10.3) ------------------------------------------


class JobLastRun(BaseModel):
    status: str
    started_at: dt.datetime
    finished_at: dt.datetime | None = None
    detail: str | None = None


class JobInfo(BaseModel):
    id: str
    name: str
    next_run: dt.datetime | None = None
    last_run: JobLastRun | None = None


class JobTriggeredResponse(BaseModel):
    status: str
    job_id: str


# --- P11-A system observability (roadmap 11.3) -------------------------------


class DataFreshness(BaseModel):
    table: str
    latest_date: dt.date | None = None
    latest_period: str | None = None
    rows: int


class ProviderStatus(BaseModel):
    name: str
    kite: KiteAuthStatus


class SystemStatusResponse(BaseModel):
    db_size_bytes: int
    db_path_redacted: str
    jobs: list[JobInfo]
    data_freshness: list[DataFreshness]
    provider: ProviderStatus
    scheduler_enabled: bool
    asOf: dt.datetime


# --- P7-C analytics (roadmap 7.3) --------------------------------------------


class VarResponse(BaseModel):
    """Single-symbol VaR/ES; var_value is null (no position size tracked)."""

    symbol: str
    method: str
    confidence: float
    var_pct: float
    var_value: float | None = None
    es_pct: float | None = None
    n_obs: int
    asOf: str
    source: str
    cached: bool


class VolatilityResponse(BaseModel):
    symbol: str
    model: str
    current_vol: float
    annualized_vol: float | None = None
    params: dict[str, Any]
    n_obs: int
    asOf: str
    source: str
    cached: bool


class PortfolioRiskRequest(BaseModel):
    weights: dict[str, float]
    confidence: float = 0.99


class PortfolioRiskResponse(BaseModel):
    symbols: list[str]
    weights: dict[str, float]
    confidence: float
    var_pct: float
    es_pct: float | None = None
    portfolio_volatility: float
    undiversified_var: float | None = None
    component_var: dict[str, float]
    sharpe: float | None = None
    sortino: float | None = None
    n_obs: int
    asOf: str
    source: str
    cached: bool


class CoverageTestResult(BaseModel):
    lr: float
    p_value: float
    decision: str


class VarBacktestResponse(BaseModel):
    symbol: str
    method: str
    confidence: float
    window: int
    n_obs: int
    exceptions: int
    exception_rate: float
    expected_exceptions: float
    kupiec: CoverageTestResult
    christoffersen: CoverageTestResult | None = None
    basel_zone: str
    asOf: str
    source: str
    cached: bool
