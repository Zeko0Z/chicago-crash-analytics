-- =============================================================================
-- Chicago Traffic Crash Analytics - POST-LOAD data quality checks (Phase 3)
--
-- One query, one row per check:
--   check_id | category | check_name | severity | measured | threshold | unit | status
--
--   measured  = how much "bad" was found (rows or %)
--   threshold = the maximum that is allowed
--   status    = PASS if measured <= threshold, otherwise FAIL (INFO rows are facts only)
--   severity  = MANDATORY -> a FAIL halts the pipeline (scripts/quality_checks.py
--                            raises QualityCheckError, the load is rolled back, exit code 3)
--               WARNING   -> logged and stored, the pipeline continues
--               INFO      -> numbers for the reconciliation report
-- Every rule and threshold is explained in DATA_QUALITY.md.
--
-- Table names are written WITHOUT schema on purpose, so the same rules can
-- check the real tables or the isolated bad-data test schema:
--   real data      : SET search_path TO core, staging, public;
--   bad-data test  : SET search_path TO qa_test;        (scripts/bad_data_test.py)
--
-- Run by hand (PowerShell, CMD or bash):
--   docker compose exec postgres psql -c "SET search_path TO core, staging, public" -f /sql/quality_checks.sql
-- or in pgAdmin: run  SET search_path TO core, staging, public;  then this file.
-- Read-only: nothing is changed.
-- =============================================================================
WITH
run AS (   -- the cleaning run that produced the data now in the fact table
    SELECT *
    FROM cleaning_runs
    WHERE status <> 'FAILED'
    ORDER BY started_at DESC
    LIMIT 1
),
fact AS (
    SELECT count(*)::numeric AS n FROM crashes
),
raw_now AS (
    SELECT count(*)::numeric AS n, max(_source_file) AS source_file, max(_loaded_at) AS loaded_at
    FROM crashes_raw
),
checks (check_id, category, check_name, severity, measured, threshold, unit) AS (

    -- =========================== A. PRIMARY KEY UNIQUENESS ===========================
    SELECT 'PK01', 'A. Primary key', 'crashes.crash_record_id has no duplicates', 'MANDATORY',
           (SELECT count(*) - count(DISTINCT crash_record_id) FROM crashes)::numeric, 0, 'rows'
    UNION ALL
    SELECT 'PK02', 'A. Primary key', 'crashes.crash_record_id is never NULL or empty', 'MANDATORY',
           (SELECT count(*) FROM crashes WHERE crash_record_id IS NULL OR btrim(crash_record_id) = '')::numeric, 0, 'rows'
    UNION ALL
    SELECT 'PK03', 'A. Primary key', 'dimension tables have no duplicate id or label', 'MANDATORY',
           (  (SELECT count(*) - count(DISTINCT weather_condition_id) + count(*) - count(DISTINCT weather_condition_name) FROM weather_condition)
            + (SELECT count(*) - count(DISTINCT lighting_condition_id) + count(*) - count(DISTINCT lighting_condition_name) FROM lighting_condition)
            + (SELECT count(*) - count(DISTINCT roadway_surface_condition_id) + count(*) - count(DISTINCT roadway_surface_condition_name) FROM roadway_surface_condition)
            + (SELECT count(*) - count(DISTINCT first_crash_type_id) + count(*) - count(DISTINCT first_crash_type_name) FROM first_crash_type)
            + (SELECT count(*) - count(DISTINCT contributory_cause_id) + count(*) - count(DISTINCT contributory_cause_name) FROM contributory_cause)
            + (SELECT count(*) - count(DISTINCT damage_category_id) + count(*) - count(DISTINCT damage_category_name) FROM damage_category)
           )::numeric, 0, 'rows'

    -- =========================== B. FOREIGN KEY INTEGRITY ===========================
    -- LEFT JOIN + "dimension row IS NULL" = a fact row pointing to a dimension row that does not exist (orphan).
    UNION ALL
    SELECT 'FK01', 'B. Foreign key', 'every weather_condition_id exists in weather_condition', 'MANDATORY',
           (SELECT count(*) FROM crashes c LEFT JOIN weather_condition d ON d.weather_condition_id = c.weather_condition_id
            WHERE c.weather_condition_id IS NOT NULL AND d.weather_condition_id IS NULL)::numeric, 0, 'orphan rows'
    UNION ALL
    SELECT 'FK02', 'B. Foreign key', 'every lighting_condition_id exists in lighting_condition', 'MANDATORY',
           (SELECT count(*) FROM crashes c LEFT JOIN lighting_condition d ON d.lighting_condition_id = c.lighting_condition_id
            WHERE c.lighting_condition_id IS NOT NULL AND d.lighting_condition_id IS NULL)::numeric, 0, 'orphan rows'
    UNION ALL
    SELECT 'FK03', 'B. Foreign key', 'every roadway_surface_condition_id exists in roadway_surface_condition', 'MANDATORY',
           (SELECT count(*) FROM crashes c LEFT JOIN roadway_surface_condition d ON d.roadway_surface_condition_id = c.roadway_surface_condition_id
            WHERE c.roadway_surface_condition_id IS NOT NULL AND d.roadway_surface_condition_id IS NULL)::numeric, 0, 'orphan rows'
    UNION ALL
    SELECT 'FK04', 'B. Foreign key', 'every first_crash_type_id exists in first_crash_type', 'MANDATORY',
           (SELECT count(*) FROM crashes c LEFT JOIN first_crash_type d ON d.first_crash_type_id = c.first_crash_type_id
            WHERE c.first_crash_type_id IS NOT NULL AND d.first_crash_type_id IS NULL)::numeric, 0, 'orphan rows'
    UNION ALL
    SELECT 'FK05', 'B. Foreign key', 'every prim_contributory_cause_id exists in contributory_cause', 'MANDATORY',
           (SELECT count(*) FROM crashes c LEFT JOIN contributory_cause d ON d.contributory_cause_id = c.prim_contributory_cause_id
            WHERE c.prim_contributory_cause_id IS NOT NULL AND d.contributory_cause_id IS NULL)::numeric, 0, 'orphan rows'
    UNION ALL
    SELECT 'FK06', 'B. Foreign key', 'every sec_contributory_cause_id exists in contributory_cause', 'MANDATORY',
           (SELECT count(*) FROM crashes c LEFT JOIN contributory_cause d ON d.contributory_cause_id = c.sec_contributory_cause_id
            WHERE c.sec_contributory_cause_id IS NOT NULL AND d.contributory_cause_id IS NULL)::numeric, 0, 'orphan rows'
    UNION ALL
    SELECT 'FK07', 'B. Foreign key', 'every damage_category_id exists in damage_category', 'MANDATORY',
           (SELECT count(*) FROM crashes c LEFT JOIN damage_category d ON d.damage_category_id = c.damage_category_id
            WHERE c.damage_category_id IS NOT NULL AND d.damage_category_id IS NULL)::numeric, 0, 'orphan rows'
    UNION ALL
    SELECT 'FK08', 'B. Foreign key', 'no dimension table is empty (6 dimensions)', 'MANDATORY',
           (  (SELECT CASE WHEN count(*) = 0 THEN 1 ELSE 0 END FROM weather_condition)
            + (SELECT CASE WHEN count(*) = 0 THEN 1 ELSE 0 END FROM lighting_condition)
            + (SELECT CASE WHEN count(*) = 0 THEN 1 ELSE 0 END FROM roadway_surface_condition)
            + (SELECT CASE WHEN count(*) = 0 THEN 1 ELSE 0 END FROM first_crash_type)
            + (SELECT CASE WHEN count(*) = 0 THEN 1 ELSE 0 END FROM contributory_cause)
            + (SELECT CASE WHEN count(*) = 0 THEN 1 ELSE 0 END FROM damage_category)
           )::numeric, 0, 'empty tables'

    -- =========================== C. NULL THRESHOLDS ===========================
    -- measured = % of fact rows where the column is NULL
    UNION ALL
    SELECT 'NL01', 'C. Null threshold', 'crash_date is never NULL (required for all questions)', 'MANDATORY',
           (SELECT 100.0 * count(*) FILTER (WHERE crash_date IS NULL) / NULLIF(count(*), 0) FROM crashes), 0, '% NULL'
    UNION ALL
    SELECT 'NL02', 'C. Null threshold', 'crash_hour / day_of_week / month never NULL (Q1)', 'MANDATORY',
           (SELECT 100.0 * count(*) FILTER (WHERE crash_hour IS NULL OR crash_day_of_week IS NULL OR crash_month IS NULL)
                   / NULLIF(count(*), 0) FROM crashes), 0, '% NULL'
    UNION ALL
    SELECT 'NL03', 'C. Null threshold', 'injuries_total NULL <= 1% (Q1, Q2, Q3)', 'MANDATORY',
           (SELECT 100.0 * count(*) FILTER (WHERE injuries_total IS NULL) / NULLIF(count(*), 0) FROM crashes), 1.0, '% NULL'
    UNION ALL
    SELECT 'NL04', 'C. Null threshold', 'prim_contributory_cause_id NULL <= 1% (Q2)', 'MANDATORY',
           (SELECT 100.0 * count(*) FILTER (WHERE prim_contributory_cause_id IS NULL) / NULLIF(count(*), 0) FROM crashes), 1.0, '% NULL'
    UNION ALL
    SELECT 'NL05', 'C. Null threshold', 'weather_condition_id NULL <= 1% (Q3)', 'MANDATORY',
           (SELECT 100.0 * count(*) FILTER (WHERE weather_condition_id IS NULL) / NULLIF(count(*), 0) FROM crashes), 1.0, '% NULL'
    UNION ALL
    SELECT 'NL06', 'C. Null threshold', 'lighting_condition_id NULL <= 1% (Q3)', 'MANDATORY',
           (SELECT 100.0 * count(*) FILTER (WHERE lighting_condition_id IS NULL) / NULLIF(count(*), 0) FROM crashes), 1.0, '% NULL'
    UNION ALL
    SELECT 'NL07', 'C. Null threshold', 'damage_category_id NULL <= 1% (Q3)', 'MANDATORY',
           (SELECT 100.0 * count(*) FILTER (WHERE damage_category_id IS NULL) / NULLIF(count(*), 0) FROM crashes), 1.0, '% NULL'
    UNION ALL
    SELECT 'NL08', 'C. Null threshold', 'latitude/longitude NULL <= 2% (maps only, not the 3 questions)', 'WARNING',
           (SELECT 100.0 * count(*) FILTER (WHERE latitude IS NULL OR longitude IS NULL) / NULLIF(count(*), 0) FROM crashes), 2.0, '% NULL'

    -- =========================== D. NUMERICAL VALIDATION ===========================
    UNION ALL
    SELECT 'NR01', 'D. Numeric range', 'no negative counts (injuries, units, lanes, speed, street no.)', 'MANDATORY',
           (SELECT count(*) FROM crashes
            WHERE injuries_total < 0 OR injuries_fatal < 0 OR injuries_incapacitating < 0
               OR injuries_non_incapacitating < 0 OR injuries_reported_not_evident < 0
               OR injuries_no_indication < 0 OR injuries_unknown < 0
               OR num_units < 0 OR lane_cnt < 0 OR posted_speed_limit < 0 OR street_no < 0)::numeric, 0, 'rows'
    UNION ALL
    SELECT 'NR02', 'D. Numeric range', 'hour 0-23, day of week 1-7, month 1-12', 'MANDATORY',
           (SELECT count(*) FROM crashes
            WHERE crash_hour NOT BETWEEN 0 AND 23 OR crash_day_of_week NOT BETWEEN 1 AND 7
               OR crash_month NOT BETWEEN 1 AND 12)::numeric, 0, 'rows'
    UNION ALL
    SELECT 'NR03', 'D. Numeric range', 'posted_speed_limit is a multiple of 5 between 5 and 70', 'MANDATORY',
           (SELECT count(*) FROM crashes
            WHERE posted_speed_limit IS NOT NULL
              AND (posted_speed_limit NOT BETWEEN 5 AND 70 OR mod(posted_speed_limit, 5) <> 0))::numeric, 0, 'rows'
    UNION ALL
    SELECT 'NR04', 'D. Numeric range', 'lane_cnt between 0 and 12', 'MANDATORY',
           (SELECT count(*) FROM crashes WHERE lane_cnt > 12)::numeric, 0, 'rows'
    UNION ALL
    SELECT 'NR05', 'D. Numeric range', 'num_units at least 1', 'MANDATORY',
           (SELECT count(*) FROM crashes WHERE num_units < 1)::numeric, 0, 'rows'
    UNION ALL
    SELECT 'NR06', 'D. Numeric range', 'coordinates inside the Chicago area (lat 41.6-42.1, lon -88.0 to -87.5)', 'MANDATORY',
           (SELECT count(*) FROM crashes
            WHERE (latitude IS NOT NULL AND latitude NOT BETWEEN 41.6 AND 42.1)
               OR (longitude IS NOT NULL AND longitude NOT BETWEEN -88.0 AND -87.5))::numeric, 0, 'rows'
    UNION ALL
    SELECT 'NR07', 'D. Numeric range', 'crash_date is not in the future', 'MANDATORY',
           (SELECT count(*) FROM crashes WHERE crash_date > localtimestamp)::numeric, 0, 'rows'
    UNION ALL
    SELECT 'NR08', 'D. Numeric range', 'hour / day of week / month agree with crash_date', 'MANDATORY',
           (SELECT count(*) FROM crashes
            WHERE crash_hour <> EXTRACT(HOUR FROM crash_date)
               OR crash_month <> EXTRACT(MONTH FROM crash_date)
               OR crash_day_of_week <> EXTRACT(DOW FROM crash_date) + 1)::numeric, 0, 'rows'
    UNION ALL
    SELECT 'NR09', 'D. Numeric range', 'police notified on or after the crash', 'MANDATORY',
           (SELECT count(*) FROM crashes WHERE date_police_notified < crash_date)::numeric, 0, 'rows'
    UNION ALL
    SELECT 'NR10', 'D. Numeric range', 'injuries_total equals the sum of its 4 parts (source issue, reported only)', 'WARNING',
           (SELECT count(*) FROM crashes
            WHERE injuries_total <> COALESCE(injuries_fatal, 0) + COALESCE(injuries_incapacitating, 0)
                                  + COALESCE(injuries_non_incapacitating, 0) + COALESCE(injuries_reported_not_evident, 0))::numeric,
           0, 'rows'

    -- =========================== E. RAW vs CLEAN RECONCILIATION ===========================
    UNION ALL
    SELECT 'RC01', 'E. Raw vs clean', 'raw rows = clean rows + rejected rows (latest run)', 'MANDATORY',
           (SELECT abs(raw_now.n - (run.clean_rows + run.rejected_rows)) FROM raw_now, run), 0, 'rows difference'
    UNION ALL
    SELECT 'RC02', 'E. Raw vs clean', 'rows in crashes = clean rows of the latest run', 'MANDATORY',
           (SELECT abs(fact.n - run.clean_rows) FROM fact, run), 0, 'rows difference'
    UNION ALL
    SELECT 'RC03', 'E. Raw vs clean', 'every rejected row is recorded in crashes_rejected with a reason', 'MANDATORY',
           (SELECT abs(run.rejected_rows - (SELECT count(*) FROM crashes_rejected j WHERE j.run_id = run.run_id)) FROM run),
           0, 'rows difference'
    UNION ALL
    SELECT 'RC04', 'E. Raw vs clean', 'every raw crash_record_id is either in crashes or in crashes_rejected', 'MANDATORY',
           (SELECT count(*)
            FROM (SELECT DISTINCT btrim(crash_record_id) AS id FROM crashes_raw
                  WHERE crash_record_id IS NOT NULL AND btrim(crash_record_id) <> '') r
            WHERE NOT EXISTS (SELECT 1 FROM crashes c WHERE c.crash_record_id = r.id)
              AND NOT EXISTS (SELECT 1 FROM crashes_rejected j, run WHERE j.run_id = run.run_id AND j.crash_record_id = r.id)
           )::numeric, 0, 'untraceable ids'
    UNION ALL
    SELECT 'RC05', 'E. Raw vs clean', 'rejected rows <= 1% of raw rows', 'MANDATORY',
           (SELECT 100.0 * run.rejected_rows / NULLIF(run.raw_rows, 0) FROM run), 1.0, '% of raw'
    UNION ALL
    SELECT 'RC06', 'E. Raw vs clean', 'the fact table was built from the raw snapshot now in staging', 'MANDATORY',
           (SELECT CASE WHEN run.raw_source_file IS NOT DISTINCT FROM raw_now.source_file
                         AND run.raw_loaded_at  IS NOT DISTINCT FROM raw_now.loaded_at THEN 0 ELSE 1 END
            FROM run, raw_now), 0, 'mismatch'
    UNION ALL
    SELECT 'IN01', 'E. Raw vs clean', 'raw rows in staging.crashes_raw', 'INFO', (SELECT n FROM raw_now), NULL, 'rows'
    UNION ALL
    SELECT 'IN02', 'E. Raw vs clean', 'clean rows loaded into crashes', 'INFO', (SELECT n FROM fact), NULL, 'rows'
    UNION ALL
    SELECT 'IN03', 'E. Raw vs clean', 'rejected rows of the latest run (incl. duplicates)', 'INFO',
           (SELECT rejected_rows::numeric FROM run), NULL, 'rows'

    -- =========================== F. CATEGORICAL CONSISTENCY ===========================
    UNION ALL
    SELECT 'CV01', 'F. Categories', 'is_undetermined is TRUE exactly for UNABLE TO DETERMINE / NOT APPLICABLE (Q2)', 'MANDATORY',
           (SELECT count(*) FROM contributory_cause
            WHERE is_undetermined <> (contributory_cause_name IN ('UNABLE TO DETERMINE', 'NOT APPLICABLE')))::numeric, 0, 'rows'
    UNION ALL
    SELECT 'CV02', 'F. Categories', 'dimension labels are trimmed and upper case (one spelling per category)', 'MANDATORY',
           (  (SELECT count(*) FROM weather_condition         WHERE weather_condition_name         <> upper(btrim(weather_condition_name)))
            + (SELECT count(*) FROM lighting_condition        WHERE lighting_condition_name        <> upper(btrim(lighting_condition_name)))
            + (SELECT count(*) FROM roadway_surface_condition WHERE roadway_surface_condition_name <> upper(btrim(roadway_surface_condition_name)))
            + (SELECT count(*) FROM first_crash_type          WHERE first_crash_type_name          <> upper(btrim(first_crash_type_name)))
            + (SELECT count(*) FROM contributory_cause        WHERE contributory_cause_name        <> upper(btrim(contributory_cause_name)))
           )::numeric, 0, 'rows'
    UNION ALL
    SELECT 'CV03', 'F. Categories', 'damage_category still has exactly the 3 official bands', 'MANDATORY',
           (SELECT abs(count(*) - 3) FROM damage_category)::numeric, 0, 'rows difference'
    UNION ALL
    SELECT 'CV04', 'F. Categories', 'weather labels outside the 12 verified in Phase 1 (new label = review it)', 'WARNING',
           (SELECT count(*) FROM weather_condition
            WHERE weather_condition_name NOT IN ('CLEAR', 'RAIN', 'UNKNOWN', 'SNOW', 'CLOUDY/OVERCAST', 'OTHER',
                  'FREEZING RAIN/DRIZZLE', 'FOG/SMOKE/HAZE', 'SLEET/HAIL', 'BLOWING SNOW',
                  'SEVERE CROSS WIND GATE', 'BLOWING SAND, SOIL, DIRT'))::numeric, 0, 'labels'
)
SELECT check_id, category, check_name, severity,
       round(measured, 4) AS measured,
       threshold,
       unit,
       CASE
           WHEN severity = 'INFO'      THEN 'INFO'
           WHEN measured <= threshold  THEN 'PASS'
           ELSE 'FAIL'                 -- also FAIL when measured is NULL (e.g. no cleaning run found)
       END AS status
FROM checks
ORDER BY check_id;
