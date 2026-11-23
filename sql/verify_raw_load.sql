-- =============================================================================
-- Chicago Traffic Crash Analytics - verify the Phase 2 raw load
--
-- Run (any shell, including Windows PowerShell / CMD):
--   docker compose exec postgres psql -f /sql/verify_raw_load.sql
-- or open it in pgAdmin: Tools -> Query Tool -> Open File, then run each query.
-- Read-only: nothing is changed.
-- =============================================================================

\echo '--- 1. How many raw rows are loaded, from which file, and when? ---'
SELECT count(*)                       AS raw_rows,
       count(DISTINCT _source_file)   AS source_files,
       max(_source_file)              AS source_file,
       max(_loaded_at)                AS loaded_at
FROM staging.crashes_raw;

\echo '--- 2. Last pipeline runs (staging.ingestion_runs) ---'
SELECT run_id, command, status, started_at, duration_seconds,
       source_row_count, records_fetched, rows_loaded, rows_replaced,
       left(error_message, 80) AS error
FROM staging.ingestion_runs
ORDER BY started_at DESC
LIMIT 10;

\echo '--- 3. Reconciliation: last successful load vs. rows now in the table (difference must be 0) ---'
SELECT r.run_id,
       r.records_fetched,
       r.rows_loaded,
       (SELECT count(*) FROM staging.crashes_raw) AS rows_in_table,
       (SELECT count(*) FROM staging.crashes_raw) - r.rows_loaded AS difference
FROM staging.ingestion_runs r
WHERE r.status = 'SUCCESS' AND r.rows_loaded IS NOT NULL
ORDER BY r.started_at DESC
LIMIT 1;

\echo '--- 4. Raw values are untouched: every source column is TEXT ---'
SELECT data_type, count(*) AS columns
FROM information_schema.columns
WHERE table_schema = 'staging' AND table_name = 'crashes_raw'
GROUP BY data_type;

\echo '--- 5. Sample rows exactly as published (dates still MM/DD/YYYY HH:MI:SS AM, labels unchanged) ---'
SELECT left(crash_record_id, 16) || '...' AS crash_record_id,
       crash_date, damage, prim_contributory_cause, latitude, location
FROM staging.crashes_raw
LIMIT 5;

\echo '--- 6. Duplicate CRASH_RECORD_ID values (= duplicates in the SOURCE; re-running the pipeline never adds more) ---'
SELECT count(*)                         AS rows,
       count(DISTINCT crash_record_id)  AS distinct_ids,
       count(*) - count(DISTINCT crash_record_id) AS extra_rows
FROM staging.crashes_raw;
