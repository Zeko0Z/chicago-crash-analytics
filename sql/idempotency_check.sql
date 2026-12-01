-- =============================================================================
-- Phase 4 - idempotency evidence: row counts + duplicate-key checks (READ-ONLY)
--
-- Run it BEFORE and AFTER each Kestra execution and compare the "rows" column:
--   docker compose exec postgres psql -f /sql/idempotency_check.sql
-- The Kestra flow runs the same file in its last task (python -m scripts.main counts).
--
-- expected_on_rerun:
--   unchanged     = the same source data loaded twice gives exactly the same count
--   must be 0     = duplicates or broken links; any other value is a defect
--   +1 per run    = audit/run-log tables: one new row per run is the intended behaviour
-- One statement only, so psql, pgAdmin and the Python runner all accept it.
-- =============================================================================
WITH latest_success AS (
    SELECT run_id FROM staging.cleaning_runs
    WHERE status = 'SUCCESS' ORDER BY started_at DESC LIMIT 1
)
SELECT check_order, layer, object_name, measure, rows, expected_on_rerun
FROM (
    -- ---------------- raw layer (Phase 2: TRUNCATE + COPY in one transaction) ----------------
    SELECT 1 AS check_order, 'raw' AS layer, 'staging.crashes_raw' AS object_name, 'rows' AS measure,
           (SELECT count(*) FROM staging.crashes_raw) AS rows, 'unchanged' AS expected_on_rerun
    UNION ALL
    SELECT 2, 'raw', 'staging.crashes_raw', 'snapshots',
           (SELECT count(DISTINCT _source_file) FROM staging.crashes_raw), 'must be 1'

    -- ---------------- core layer (Phase 3: dimensions ON CONFLICT, fact TRUNCATE + INSERT) -------
    UNION ALL
    SELECT 10, 'core', 'core.crashes', 'rows',
           (SELECT count(*) FROM core.crashes), 'unchanged'
    UNION ALL
    SELECT 11, 'core', 'core.crashes', 'duplicate ids',
           (SELECT count(*) - count(DISTINCT crash_record_id) FROM core.crashes), 'must be 0'
    UNION ALL
    SELECT 12, 'core', 'core.crashes', 'orphan foreign keys',
           (SELECT count(*) FROM core.crashes c
             WHERE (c.weather_condition_id IS NOT NULL AND NOT EXISTS
                        (SELECT 1 FROM core.weather_condition d WHERE d.weather_condition_id = c.weather_condition_id))
                OR (c.lighting_condition_id IS NOT NULL AND NOT EXISTS
                        (SELECT 1 FROM core.lighting_condition d WHERE d.lighting_condition_id = c.lighting_condition_id))
                OR (c.roadway_surface_condition_id IS NOT NULL AND NOT EXISTS
                        (SELECT 1 FROM core.roadway_surface_condition d
                          WHERE d.roadway_surface_condition_id = c.roadway_surface_condition_id))
                OR (c.first_crash_type_id IS NOT NULL AND NOT EXISTS
                        (SELECT 1 FROM core.first_crash_type d WHERE d.first_crash_type_id = c.first_crash_type_id))
                OR (c.prim_contributory_cause_id IS NOT NULL AND NOT EXISTS
                        (SELECT 1 FROM core.contributory_cause d
                          WHERE d.contributory_cause_id = c.prim_contributory_cause_id))
                OR (c.sec_contributory_cause_id IS NOT NULL AND NOT EXISTS
                        (SELECT 1 FROM core.contributory_cause d
                          WHERE d.contributory_cause_id = c.sec_contributory_cause_id))
                OR (c.damage_category_id IS NOT NULL AND NOT EXISTS
                        (SELECT 1 FROM core.damage_category d WHERE d.damage_category_id = c.damage_category_id))),
           'must be 0'
    UNION ALL
    SELECT 13, 'core', 'core.weather_condition', 'rows',
           (SELECT count(*) FROM core.weather_condition), 'unchanged'
    UNION ALL
    SELECT 14, 'core', 'core.lighting_condition', 'rows',
           (SELECT count(*) FROM core.lighting_condition), 'unchanged'
    UNION ALL
    SELECT 15, 'core', 'core.roadway_surface_condition', 'rows',
           (SELECT count(*) FROM core.roadway_surface_condition), 'unchanged'
    UNION ALL
    SELECT 16, 'core', 'core.first_crash_type', 'rows',
           (SELECT count(*) FROM core.first_crash_type), 'unchanged'
    UNION ALL
    SELECT 17, 'core', 'core.contributory_cause', 'rows',
           (SELECT count(*) FROM core.contributory_cause), 'unchanged'
    UNION ALL
    SELECT 18, 'core', 'core.damage_category', 'rows',
           (SELECT count(*) FROM core.damage_category), 'unchanged'
    UNION ALL
    SELECT 19, 'core', 'all 6 dimension tables', 'duplicate labels',
           (SELECT (SELECT count(*) - count(DISTINCT weather_condition_name) FROM core.weather_condition)
                 + (SELECT count(*) - count(DISTINCT lighting_condition_name) FROM core.lighting_condition)
                 + (SELECT count(*) - count(DISTINCT roadway_surface_condition_name) FROM core.roadway_surface_condition)
                 + (SELECT count(*) - count(DISTINCT first_crash_type_name) FROM core.first_crash_type)
                 + (SELECT count(*) - count(DISTINCT contributory_cause_name) FROM core.contributory_cause)
                 + (SELECT count(*) - count(DISTINCT damage_category_name) FROM core.damage_category)),
           'must be 0'
    UNION ALL
    SELECT 20, 'core', 'staging.crashes_rejected', 'rows (latest run)',
           (SELECT count(*) FROM staging.crashes_rejected r JOIN latest_success l USING (run_id)), 'unchanged'

    -- ---------------- analytics layer (views read core; no data of their own) ----------------
    UNION ALL
    SELECT 30, 'analytics', 'analytics.v_q1_injury_rate_by_day_hour', 'rows',
           (SELECT count(*) FROM analytics.v_q1_injury_rate_by_day_hour), 'unchanged'
    UNION ALL
    SELECT 31, 'analytics', 'analytics.v_q2_cause_severity', 'rows',
           (SELECT count(*) FROM analytics.v_q2_cause_severity), 'unchanged'
    UNION ALL
    SELECT 32, 'analytics', 'analytics.v_q3_weather_lighting_risk', 'rows',
           (SELECT count(*) FROM analytics.v_q3_weather_lighting_risk), 'unchanged'

    -- ---------------- run logs (audit trail: they SHOULD grow) ----------------
    UNION ALL
    SELECT 40, 'audit', 'staging.ingestion_runs', 'runs',
           (SELECT count(*) FROM staging.ingestion_runs), '+1 per run'
    UNION ALL
    SELECT 41, 'audit', 'staging.cleaning_runs', 'runs',
           (SELECT count(*) FROM staging.cleaning_runs), '+1 per run'
) AS checks
ORDER BY check_order;
