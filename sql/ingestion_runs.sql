-- =============================================================================
-- Chicago Traffic Crash Analytics - ingestion run log (Phase 2)
--
-- One row per pipeline run: when it ran, what it downloaded, how many records
-- were fetched and loaded, and the error if it failed. Lets you prove in
-- pgAdmin that the ingestion really happened.
--
-- This file runs in two situations (it is safe to run many times):
--   * automatically on the FIRST start of a new database volume
--     (mounted into /docker-entrypoint-initdb.d by docker-compose.yml);
--   * by the Python pipeline at the start of every run, so databases created
--     in Phase 1 (volume already initialised) get the table too.
-- =============================================================================

CREATE SCHEMA IF NOT EXISTS staging;

CREATE TABLE IF NOT EXISTS staging.ingestion_runs (
    run_id              TEXT PRIMARY KEY,          -- UTC start time + random part, e.g. 20261121T094512Z-3f9a1c
    command             TEXT        NOT NULL,      -- run / load / profile / check
    status              TEXT        NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    started_at          TIMESTAMPTZ NOT NULL,
    finished_at         TIMESTAMPTZ,
    duration_seconds    NUMERIC(10,1),
    source_url          TEXT,                      -- official CSV export URL
    source_status       TEXT,                      -- result of the API pre-flight check
    source_row_count    BIGINT,                    -- row count reported by the API at start
    source_file         TEXT,                      -- landing file name in data/raw (= _source_file)
    file_bytes          BIGINT,
    file_sha256         TEXT,                      -- checksum of the untouched landing file
    records_fetched     BIGINT,                    -- records in the landing file
    rows_loaded         BIGINT,                    -- rows in staging.crashes_raw after COPY
    rows_replaced       BIGINT,                    -- rows of the previous snapshot (full refresh)
    error_message       TEXT
);

COMMENT ON TABLE staging.ingestion_runs IS
    'Phase 2 run log written by the Python ingestion pipeline (scripts/database.py). One row per run.';
