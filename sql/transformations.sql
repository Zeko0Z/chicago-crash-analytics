-- =============================================================================
-- Chicago Traffic Crash Analytics - Phase 3 transformations (clean file -> star schema)
--
-- scripts/load_core.py runs the named steps below IN ONE TRANSACTION:
--
--   create_temp_table  -> COPY data/clean/crashes_clean_<run>.csv (Python-cleaned)
--   load_dimensions    -> new category labels become dimension rows
--   load_fact          -> core.crashes is replaced by the cleaned snapshot,
--                         labels are turned into foreign keys with JOINs
--   (then the post-load quality checks run; any mandatory FAIL -> ROLLBACK)
--
-- Python already cleaned the values. This SQL only does relational work:
-- surrogate keys, foreign keys and the full refresh of the fact table.
-- The raw table staging.crashes_raw is never read or changed here.
-- Each step starts with a line "-- @step <name>"; do not remove those lines.
-- =============================================================================

-- @step create_temp_table
-- Typed copy of the clean CSV. TEMP = private to this session; ON COMMIT DROP = gone after the transaction.
-- COPY casts every text value to these types; a value that cannot be cast stops the load.
CREATE TEMP TABLE tmp_clean_crashes (
    crash_record_id                 VARCHAR(128),
    crash_date                      TIMESTAMP,
    crash_date_est_i                BOOLEAN,
    date_police_notified            TIMESTAMP,
    crash_hour                      SMALLINT,
    crash_day_of_week               SMALLINT,
    crash_month                     SMALLINT,
    weather_condition               VARCHAR(100),
    lighting_condition              VARCHAR(100),
    roadway_surface_cond            VARCHAR(100),
    first_crash_type                VARCHAR(100),
    prim_contributory_cause         VARCHAR(150),
    sec_contributory_cause          VARCHAR(150),
    damage                          VARCHAR(50),
    crash_type                      VARCHAR(50),
    report_type                     VARCHAR(50),
    traffic_control_device          VARCHAR(100),
    device_condition                VARCHAR(100),
    trafficway_type                 VARCHAR(100),
    alignment                       VARCHAR(100),
    road_defect                     VARCHAR(100),
    most_severe_injury              VARCHAR(50),
    work_zone_type                  VARCHAR(50),
    posted_speed_limit              SMALLINT,
    lane_cnt                        INTEGER,
    num_units                       SMALLINT,
    intersection_related_i          BOOLEAN,
    not_right_of_way_i              BOOLEAN,
    hit_and_run_i                   BOOLEAN,
    photos_taken_i                  BOOLEAN,
    statements_taken_i              BOOLEAN,
    dooring_i                       BOOLEAN,
    work_zone_i                     BOOLEAN,
    workers_present_i               BOOLEAN,
    injuries_total                  SMALLINT,
    injuries_fatal                  SMALLINT,
    injuries_incapacitating         SMALLINT,
    injuries_non_incapacitating     SMALLINT,
    injuries_reported_not_evident   SMALLINT,
    injuries_no_indication          SMALLINT,
    injuries_unknown                SMALLINT,
    street_no                       INTEGER,
    street_direction                VARCHAR(2),
    street_name                     VARCHAR(100),
    beat_of_occurrence              SMALLINT,
    latitude                        NUMERIC(9,6),
    longitude                       NUMERIC(9,6),
    idot_control_no                 VARCHAR(50)
) ON COMMIT DROP;

-- @step load_dimensions
-- Every label that appears in the clean data gets one row in its dimension table.
-- ON CONFLICT DO NOTHING: labels that already exist keep their surrogate id, so ids
-- stay stable between runs. damage_category is a CLOSED dimension (3 fixed bands,
-- seeded in schema.sql); unknown damage labels were already set to NULL by cleaning.
INSERT INTO core.weather_condition (weather_condition_name)
SELECT DISTINCT weather_condition FROM tmp_clean_crashes
WHERE weather_condition IS NOT NULL
ON CONFLICT (weather_condition_name) DO NOTHING;

INSERT INTO core.lighting_condition (lighting_condition_name)
SELECT DISTINCT lighting_condition FROM tmp_clean_crashes
WHERE lighting_condition IS NOT NULL
ON CONFLICT (lighting_condition_name) DO NOTHING;

INSERT INTO core.roadway_surface_condition (roadway_surface_condition_name)
SELECT DISTINCT roadway_surface_cond FROM tmp_clean_crashes
WHERE roadway_surface_cond IS NOT NULL
ON CONFLICT (roadway_surface_condition_name) DO NOTHING;

INSERT INTO core.first_crash_type (first_crash_type_name)
SELECT DISTINCT first_crash_type FROM tmp_clean_crashes
WHERE first_crash_type IS NOT NULL
ON CONFLICT (first_crash_type_name) DO NOTHING;

-- One cause dimension serves two roles: primary and secondary cause (role-playing dimension).
INSERT INTO core.contributory_cause (contributory_cause_name)
SELECT prim_contributory_cause FROM tmp_clean_crashes WHERE prim_contributory_cause IS NOT NULL
UNION
SELECT sec_contributory_cause  FROM tmp_clean_crashes WHERE sec_contributory_cause  IS NOT NULL
ON CONFLICT (contributory_cause_name) DO NOTHING;

-- Labels that carry no real cause are flagged, so Q2 can exclude them.
UPDATE core.contributory_cause
SET is_undetermined = (contributory_cause_name IN ('UNABLE TO DETERMINE', 'NOT APPLICABLE'))
WHERE is_undetermined IS DISTINCT FROM (contributory_cause_name IN ('UNABLE TO DETERMINE', 'NOT APPLICABLE'));

-- @step load_fact
-- Full refresh: the fact table always equals the latest cleaned snapshot (same strategy as Phase 2).
-- TRUNCATE is transactional: if anything later fails, ROLLBACK restores the previous rows.
TRUNCATE TABLE core.crashes;

-- LEFT JOIN (not INNER JOIN): a crash whose label is NULL must still be loaded,
-- with a NULL foreign key. An INNER JOIN would silently drop those crashes.
INSERT INTO core.crashes (
    crash_record_id, crash_date, crash_date_est_i, date_police_notified,
    crash_hour, crash_day_of_week, crash_month,
    weather_condition_id, lighting_condition_id, roadway_surface_condition_id, first_crash_type_id,
    prim_contributory_cause_id, sec_contributory_cause_id, damage_category_id,
    crash_type, report_type, traffic_control_device, device_condition, trafficway_type,
    alignment, road_defect, most_severe_injury, work_zone_type,
    posted_speed_limit, lane_cnt, num_units,
    intersection_related_i, not_right_of_way_i, hit_and_run_i, photos_taken_i,
    statements_taken_i, dooring_i, work_zone_i, workers_present_i,
    injuries_total, injuries_fatal, injuries_incapacitating, injuries_non_incapacitating,
    injuries_reported_not_evident, injuries_no_indication, injuries_unknown,
    street_no, street_direction, street_name, beat_of_occurrence,
    latitude, longitude, idot_control_no
)
SELECT
    t.crash_record_id, t.crash_date, t.crash_date_est_i, t.date_police_notified,
    t.crash_hour, t.crash_day_of_week, t.crash_month,
    w.weather_condition_id, l.lighting_condition_id, s.roadway_surface_condition_id, f.first_crash_type_id,
    pc.contributory_cause_id, sc.contributory_cause_id, d.damage_category_id,
    t.crash_type, t.report_type, t.traffic_control_device, t.device_condition, t.trafficway_type,
    t.alignment, t.road_defect, t.most_severe_injury, t.work_zone_type,
    t.posted_speed_limit, t.lane_cnt, t.num_units,
    t.intersection_related_i, t.not_right_of_way_i, t.hit_and_run_i, t.photos_taken_i,
    t.statements_taken_i, t.dooring_i, t.work_zone_i, t.workers_present_i,
    t.injuries_total, t.injuries_fatal, t.injuries_incapacitating, t.injuries_non_incapacitating,
    t.injuries_reported_not_evident, t.injuries_no_indication, t.injuries_unknown,
    t.street_no, t.street_direction, t.street_name, t.beat_of_occurrence,
    t.latitude, t.longitude, t.idot_control_no
FROM tmp_clean_crashes t
LEFT JOIN core.weather_condition         w  ON w.weather_condition_name          = t.weather_condition
LEFT JOIN core.lighting_condition        l  ON l.lighting_condition_name         = t.lighting_condition
LEFT JOIN core.roadway_surface_condition s  ON s.roadway_surface_condition_name  = t.roadway_surface_cond
LEFT JOIN core.first_crash_type          f  ON f.first_crash_type_name           = t.first_crash_type
LEFT JOIN core.contributory_cause        pc ON pc.contributory_cause_name        = t.prim_contributory_cause
LEFT JOIN core.contributory_cause        sc ON sc.contributory_cause_name        = t.sec_contributory_cause
LEFT JOIN core.damage_category           d  ON d.damage_category_name            = t.damage;

-- Fresh planner statistics for the quality checks and the analytical views.
ANALYZE core.crashes;
