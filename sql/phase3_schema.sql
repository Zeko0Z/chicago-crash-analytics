-- =============================================================================
-- Chicago Traffic Crash Analytics - Phase 3 additions to the relational model
--
-- What this file adds (nothing is dropped, raw data is never touched):
--   1. Stricter constraints on core.crashes and the lookup (dimension) tables,
--      matching the Phase 3 cleaning rules (defense in depth).
--   2. Three audit tables in "staging" that make cleaning traceable:
--        staging.cleaning_runs          one row per transform run (row counts)
--        staging.crashes_rejected       every raw row that was not loaded + why
--        staging.quality_check_results  PASS/FAIL of every post-load check
--
-- Safe to run many times. It runs:
--   * automatically on the FIRST start of an empty database volume
--     (docker-compose.yml mounts it as /docker-entrypoint-initdb.d/04_phase3_schema.sql);
--   * from the Python pipeline at the start of every transform run, so databases
--     created in Phase 1/2 get the same objects.
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1. Stricter rules on core.crashes (the fact table)
-- -----------------------------------------------------------------------------
-- Hour, day of week and month are always derived from crash_date by the
-- cleaning step, so they can never be missing.
ALTER TABLE core.crashes ALTER COLUMN crash_hour        SET NOT NULL;
ALTER TABLE core.crashes ALTER COLUMN crash_day_of_week SET NOT NULL;
ALTER TABLE core.crashes ALTER COLUMN crash_month       SET NOT NULL;

DO $$
DECLARE
    c RECORD;
BEGIN
    FOR c IN
        SELECT * FROM (VALUES
            -- Posted limits are signed in 5 mph steps (MUTCD 2B.13); Illinois maximum is 70 mph.
            ('core.crashes', 'chk_speed_limit_valid',
             'CHECK (posted_speed_limit IS NULL OR (posted_speed_limit BETWEEN 5 AND 70 AND posted_speed_limit % 5 = 0))'),
            -- More than 12 lanes does not exist on Chicago streets (values up to 1,191,625 in the source).
            ('core.crashes', 'chk_lane_cnt_range',
             'CHECK (lane_cnt IS NULL OR lane_cnt BETWEEN 0 AND 12)'),
            -- A crash involves at least one unit (vehicle, pedestrian, cyclist ...).
            ('core.crashes', 'chk_num_units_min',
             'CHECK (num_units IS NULL OR num_units >= 1)'),
            -- The police cannot be notified before the crash happened.
            ('core.crashes', 'chk_police_after_crash',
             'CHECK (date_police_notified IS NULL OR date_police_notified >= crash_date)'),
            -- Coordinates must be inside an approximate Chicago bounding box (0 = placeholder in the source).
            ('core.crashes', 'chk_chicago_latitude',
             'CHECK (latitude IS NULL OR latitude BETWEEN 41.6 AND 42.1)'),
            ('core.crashes', 'chk_chicago_longitude',
             'CHECK (longitude IS NULL OR longitude BETWEEN -88.0 AND -87.5)'),
            -- Street direction is one of the four compass letters.
            ('core.crashes', 'chk_street_direction',
             'CHECK (street_direction IS NULL OR street_direction IN (''N'', ''S'', ''E'', ''W''))'),
            -- Dimension labels are stored cleaned: trimmed and upper case (one spelling per category).
            ('core.weather_condition', 'chk_weather_label_clean',
             'CHECK (weather_condition_name = upper(btrim(weather_condition_name)))'),
            ('core.lighting_condition', 'chk_lighting_label_clean',
             'CHECK (lighting_condition_name = upper(btrim(lighting_condition_name)))'),
            ('core.roadway_surface_condition', 'chk_surface_label_clean',
             'CHECK (roadway_surface_condition_name = upper(btrim(roadway_surface_condition_name)))'),
            ('core.first_crash_type', 'chk_first_crash_type_label_clean',
             'CHECK (first_crash_type_name = upper(btrim(first_crash_type_name)))'),
            ('core.contributory_cause', 'chk_cause_label_clean',
             'CHECK (contributory_cause_name = upper(btrim(contributory_cause_name)))')
        ) AS t(table_name, constraint_name, definition)
    LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_constraint
                       WHERE conname = c.constraint_name AND conrelid = c.table_name::regclass) THEN
            EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I %s', c.table_name, c.constraint_name, c.definition);
        END IF;
    END LOOP;
END $$;

-- Indexes for the two foreign keys that had none in Phase 1 (faster joins and FK checks).
CREATE INDEX IF NOT EXISTS idx_crashes_first_crash_type ON core.crashes (first_crash_type_id);
CREATE INDEX IF NOT EXISTS idx_crashes_sec_cause        ON core.crashes (sec_contributory_cause_id);

-- -----------------------------------------------------------------------------
-- 2. Audit tables (traceability of cleaning and quality checks)
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS staging.cleaning_runs (
    run_id                  TEXT PRIMARY KEY,               -- e.g. 20261121T150102Z-a1b2c3
    status                  TEXT        NOT NULL CHECK (status IN ('RUNNING', 'SUCCESS', 'FAILED')),
    failed_step             TEXT,                           -- cleaning / pre_load_validation / load / quality_checks / analytics
    started_at              TIMESTAMPTZ NOT NULL,
    finished_at             TIMESTAMPTZ,
    duration_seconds        NUMERIC(10,1),
    raw_source_file         TEXT,                           -- staging snapshot that was cleaned (_source_file)
    raw_loaded_at           TIMESTAMPTZ,                    -- and its _loaded_at
    raw_rows                BIGINT CHECK (raw_rows >= 0),
    clean_rows              BIGINT CHECK (clean_rows >= 0),
    rejected_rows           BIGINT CHECK (rejected_rows >= 0),   -- includes removed duplicates
    duplicate_rows_removed  BIGINT CHECK (duplicate_rows_removed >= 0),
    rule_counts             JSONB,                          -- rows/values changed per cleaning rule
    quality_failed          INTEGER,
    quality_warnings        INTEGER,
    error_message           TEXT,
    -- Reconciliation must always hold: every raw row is either loaded or rejected.
    CONSTRAINT chk_cleaning_counts CHECK (
        raw_rows IS NULL OR clean_rows IS NULL OR rejected_rows IS NULL
        OR raw_rows = clean_rows + rejected_rows)
);

COMMENT ON TABLE staging.cleaning_runs IS
    'Phase 3: one row per transform run with raw / clean / rejected row counts and rows changed per cleaning rule.';

CREATE TABLE IF NOT EXISTS staging.crashes_rejected (
    run_id          TEXT   NOT NULL REFERENCES staging.cleaning_runs (run_id) ON DELETE CASCADE,
    raw_row_number  BIGINT NOT NULL,     -- position of the row in the ordered raw read of that run
    crash_record_id TEXT,                -- NULL when the raw row had no id
    rule_id         TEXT   NOT NULL,     -- cleaning rule that rejected the row (see DATA_QUALITY.md)
    reason          TEXT   NOT NULL,
    raw_record      JSONB  NOT NULL,     -- the raw values, unchanged, for traceability
    PRIMARY KEY (run_id, raw_row_number)
);

CREATE INDEX IF NOT EXISTS idx_crashes_rejected_id ON staging.crashes_rejected (crash_record_id);

COMMENT ON TABLE staging.crashes_rejected IS
    'Phase 3 quarantine: raw rows that were not loaded into core (missing id, invalid date, duplicates ...), with the rule and the original values.';

CREATE TABLE IF NOT EXISTS staging.quality_check_results (
    run_id      TEXT        NOT NULL,   -- transform run id, or the id of a manual / test run
    context     TEXT        NOT NULL,   -- transform-gate / manual / bad-data-test
    check_id    TEXT        NOT NULL,
    category    TEXT        NOT NULL,
    check_name  TEXT        NOT NULL,
    severity    TEXT        NOT NULL CHECK (severity IN ('MANDATORY', 'WARNING', 'INFO')),
    measured    NUMERIC,
    threshold   NUMERIC,
    unit        TEXT,
    status      TEXT        NOT NULL CHECK (status IN ('PASS', 'FAIL', 'INFO')),
    checked_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (run_id, check_id)
);

COMMENT ON TABLE staging.quality_check_results IS
    'Phase 3: result of every post-load quality check (sql/quality_checks.sql) per run.';
