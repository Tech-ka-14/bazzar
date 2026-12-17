-- 0006_scheduled_jobs.sql — P10-A: append-only scheduler execution audit.
-- APScheduler uses only its in-memory jobstore. DuckDB is the sole persistent
-- store, and scheduled_for drives coalesced catch-up after a process outage.
-- scheduled_for is NULL for manual API runs so they do not alter cron history.

CREATE SEQUENCE IF NOT EXISTS scheduled_job_runs_id_seq START 1;

CREATE TABLE IF NOT EXISTS scheduled_job_runs (
    id BIGINT PRIMARY KEY DEFAULT nextval('scheduled_job_runs_id_seq'),
    job_id VARCHAR NOT NULL,
    scheduled_for TIMESTAMP,
    started_at TIMESTAMP NOT NULL,
    finished_at TIMESTAMP,
    status VARCHAR NOT NULL CHECK (status IN ('success', 'partial', 'failed', 'missed-catchup')),
    detail VARCHAR
);
