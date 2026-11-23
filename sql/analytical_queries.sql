-- =============================================================================
-- Chicago Traffic Crash Analytics - analytical SQL (Phase 3)
--
-- Exploration queries on the star schema (fact core.crashes + 6 dimensions)
-- that answer the THREE ORIGINAL QUESTIONS from Phase 1 (docs/proposal.md):
--   Q1  When are crashes most dangerous?   (day of week x hour -> % injury crashes)
--   Q2  Which primary causes are the most dangerous?   (severe crashes per 1,000)
--   Q3  Do weather and light matter?   (injury rate vs average, share > $1,500 damage)
-- The final answers are also saved as views in sql/views.sql (analytics.v_q1/2/3...).
--
-- Analysis window for all questions: 2018-01-01 .. 2025-12-31 (complete years with
-- citywide coverage; coverage only starts Sept 2017, 2026 is incomplete).
--
-- Run all:  docker compose exec postgres psql -f /sql/analytical_queries.sql
-- Each query has a header: WHAT it calculates, TABLES, WHY the JOIN, QUESTION.
-- =============================================================================

\echo '=== A1. Fact and dimension sizes (star schema overview) ==='
-- WHAT     : number of rows in the fact table and in every dimension
-- TABLES   : core.crashes + the 6 dimension tables
-- JOIN     : none - simple counts, shows the shape of the star schema
-- QUESTION : context for all three questions
SELECT 'core.crashes (fact)' AS table_name, count(*) AS rows FROM core.crashes
UNION ALL SELECT 'core.weather_condition',         count(*) FROM core.weather_condition
UNION ALL SELECT 'core.lighting_condition',        count(*) FROM core.lighting_condition
UNION ALL SELECT 'core.roadway_surface_condition', count(*) FROM core.roadway_surface_condition
UNION ALL SELECT 'core.first_crash_type',          count(*) FROM core.first_crash_type
UNION ALL SELECT 'core.contributory_cause',        count(*) FROM core.contributory_cause
UNION ALL SELECT 'core.damage_category',           count(*) FROM core.damage_category;


\echo '=== Q1a. Ten most dangerous day x hour combinations ==='
-- WHAT     : % of crashes with at least one injury for every day-of-week x hour cell
-- TABLES   : core.crashes only
-- JOIN     : NOT needed - day of week and hour are columns of the fact table itself
--            (derived from crash_date during cleaning). A single-table GROUP BY is enough.
-- QUESTION : Q1 - when are crashes most dangerous?
SELECT
    CASE crash_day_of_week WHEN 1 THEN 'Sunday' WHEN 2 THEN 'Monday' WHEN 3 THEN 'Tuesday'
         WHEN 4 THEN 'Wednesday' WHEN 5 THEN 'Thursday' WHEN 6 THEN 'Friday' ELSE 'Saturday' END AS day_name,
    crash_hour,
    count(*)                                                         AS crashes,
    count(*) FILTER (WHERE injuries_total > 0)                       AS injury_crashes,
    round(100.0 * count(*) FILTER (WHERE injuries_total > 0) / count(*), 2) AS injury_crash_pct
FROM core.crashes
WHERE crash_date >= DATE '2018-01-01' AND crash_date < DATE '2026-01-01'
GROUP BY crash_day_of_week, crash_hour
HAVING count(*) >= 500                         -- ignore cells too small for a stable percentage
ORDER BY injury_crash_pct DESC
LIMIT 10;


\echo '=== Q1b. Weekday vs weekend by time of day (CASE WHEN buckets) ==='
-- WHAT     : injury-crash % for 4 time-of-day bands, split weekday / weekend
-- TABLES   : core.crashes only
-- JOIN     : not needed (single table); CASE WHEN builds the buckets
-- QUESTION : Q1 - is the night or the rush hour more dangerous, and does the weekend differ?
SELECT
    CASE WHEN crash_day_of_week IN (1, 7) THEN 'Weekend' ELSE 'Weekday' END AS day_type,
    CASE WHEN crash_hour BETWEEN 0 AND 5   THEN '1 Night (00-05)'
         WHEN crash_hour BETWEEN 6 AND 11  THEN '2 Morning (06-11)'
         WHEN crash_hour BETWEEN 12 AND 17 THEN '3 Afternoon (12-17)'
         ELSE                                   '4 Evening (18-23)' END   AS time_band,
    count(*)                                                              AS crashes,
    round(100.0 * avg(CASE WHEN injuries_total > 0 THEN 1 ELSE 0 END), 2) AS injury_crash_pct,
    round(1000.0 * avg(CASE WHEN injuries_fatal + injuries_incapacitating > 0 THEN 1 ELSE 0 END), 2)
                                                                          AS severe_per_1000
FROM core.crashes
WHERE crash_date >= DATE '2018-01-01' AND crash_date < DATE '2026-01-01'
GROUP BY 1, 2
ORDER BY 1, 2;


\echo '=== Q2a. Most dangerous primary causes (INNER JOIN fact -> cause dimension) ==='
-- WHAT     : crashes, fatalities and severe crashes per 1,000 for each primary cause
-- TABLES   : core.crashes (fact) INNER JOIN core.contributory_cause (dimension, role = primary cause)
-- JOIN     : the fact only stores prim_contributory_cause_id (a number). The JOIN brings the
--            cause NAME and the is_undetermined flag. INNER JOIN is correct here: a crash
--            without a primary cause cannot be part of a ranking of causes.
-- QUESTION : Q2 - which causes are the most dangerous? (>= 1,000 crashes, undetermined excluded)
SELECT
    cc.contributory_cause_name                                               AS primary_cause,
    count(*)                                                                 AS crashes,
    sum(c.injuries_fatal)                                                    AS fatalities,
    count(*) FILTER (WHERE c.injuries_fatal + c.injuries_incapacitating > 0) AS severe_crashes,
    round(1000.0 * count(*) FILTER (WHERE c.injuries_fatal + c.injuries_incapacitating > 0) / count(*), 2)
                                                                             AS severe_per_1000
FROM core.crashes c
INNER JOIN core.contributory_cause cc ON cc.contributory_cause_id = c.prim_contributory_cause_id
WHERE c.crash_date >= DATE '2018-01-01' AND c.crash_date < DATE '2026-01-01'
  AND NOT cc.is_undetermined
GROUP BY cc.contributory_cause_name
HAVING count(*) >= 1000                        -- small groups give unstable rates
ORDER BY severe_per_1000 DESC
LIMIT 10;


\echo '=== Q2b. Primary + secondary cause pairs (same dimension joined twice = role-playing) ==='
-- WHAT     : the most frequent combinations of primary and secondary cause among severe crashes
-- TABLES   : core.crashes JOIN core.contributory_cause TWICE (aliases pc and sc)
-- JOIN     : one dimension plays two roles. pc = primary cause, sc = secondary cause.
--            LEFT JOIN for sc because many crashes have no useful secondary cause.
-- QUESTION : Q2 - which causes appear together in the most serious crashes?
SELECT
    pc.contributory_cause_name                         AS primary_cause,
    COALESCE(sc.contributory_cause_name, '(none)')     AS secondary_cause,
    count(*)                                           AS severe_crashes
FROM core.crashes c
INNER JOIN core.contributory_cause pc ON pc.contributory_cause_id = c.prim_contributory_cause_id
LEFT  JOIN core.contributory_cause sc ON sc.contributory_cause_id = c.sec_contributory_cause_id
WHERE c.injuries_fatal + c.injuries_incapacitating > 0
  AND c.crash_date >= DATE '2018-01-01' AND c.crash_date < DATE '2026-01-01'
  AND NOT pc.is_undetermined
GROUP BY pc.contributory_cause_name, COALESCE(sc.contributory_cause_name, '(none)')
HAVING count(*) >= 20
ORDER BY severe_crashes DESC
LIMIT 10;


\echo '=== Q3a. Weather: injury rate vs the average, and share of damage over $1,500 ==='
-- WHAT     : for each weather label: crashes, injury-crash %, relative risk (1.00 = average),
--            % of crashes with damage OVER $1,500
-- TABLES   : core.crashes + core.weather_condition + core.damage_category
-- JOIN     : weather_condition gives the label; damage_category gives the damage band name.
--            LEFT JOIN damage_category so crashes without a damage band still count in the totals.
-- QUESTION : Q3 - do weather conditions raise or lower the injury-crash rate?
WITH base AS (
    SELECT w.weather_condition_name AS weather,
           (c.injuries_total > 0)   AS is_injury,
           d.damage_category_name   AS damage
    FROM core.crashes c
    INNER JOIN core.weather_condition w ON w.weather_condition_id = c.weather_condition_id
    LEFT  JOIN core.damage_category   d ON d.damage_category_id   = c.damage_category_id
    WHERE c.crash_date >= DATE '2018-01-01' AND c.crash_date < DATE '2026-01-01'
      AND w.weather_condition_name <> 'UNKNOWN'
)
SELECT weather,
       count(*)                                                                       AS crashes,
       round(100.0 * count(*) FILTER (WHERE is_injury) / count(*), 2)                 AS injury_crash_pct,
       round((1.0 * count(*) FILTER (WHERE is_injury) / count(*))
             / (SELECT 1.0 * count(*) FILTER (WHERE is_injury) / count(*) FROM base), 2) AS relative_risk,
       round(100.0 * count(*) FILTER (WHERE damage = 'OVER $1,500') / count(*), 2)    AS over_1500_pct
FROM base
GROUP BY weather
HAVING count(*) >= 500
ORDER BY relative_risk DESC;


\echo '=== Q3b. Lighting: same measures per lighting condition ==='
-- WHAT     : injury-crash % and relative risk for each lighting label
-- TABLES   : core.crashes + core.lighting_condition
-- JOIN     : INNER JOIN to read the lighting label (UNKNOWN excluded, NULL ids cannot match)
-- QUESTION : Q3 - does darkness raise the injury-crash rate?
SELECT l.lighting_condition_name                                            AS lighting,
       count(*)                                                             AS crashes,
       round(100.0 * count(*) FILTER (WHERE c.injuries_total > 0) / count(*), 2) AS injury_crash_pct
FROM core.crashes c
INNER JOIN core.lighting_condition l ON l.lighting_condition_id = c.lighting_condition_id
WHERE c.crash_date >= DATE '2018-01-01' AND c.crash_date < DATE '2026-01-01'
  AND l.lighting_condition_name <> 'UNKNOWN'
GROUP BY l.lighting_condition_name
HAVING count(*) >= 500
ORDER BY injury_crash_pct DESC;


\echo '=== J1. INNER JOIN vs LEFT JOIN: how many crashes would an INNER JOIN lose? ==='
-- WHAT     : row counts of the same join written as INNER and as LEFT JOIN, per dimension
-- TABLES   : core.crashes + weather / lighting / damage / secondary cause dimensions
-- JOIN     : demonstrates the difference: INNER keeps only matching rows; LEFT keeps every
--            crash and puts NULL where there is no dimension row (here: NULL foreign keys).
-- QUESTION : supports all questions - explains why the base view uses LEFT JOIN
SELECT 'weather_condition' AS dimension,
       (SELECT count(*) FROM core.crashes c JOIN core.weather_condition w ON w.weather_condition_id = c.weather_condition_id) AS inner_join_rows,
       (SELECT count(*) FROM core.crashes c LEFT JOIN core.weather_condition w ON w.weather_condition_id = c.weather_condition_id) AS left_join_rows
UNION ALL
SELECT 'damage_category',
       (SELECT count(*) FROM core.crashes c JOIN core.damage_category d ON d.damage_category_id = c.damage_category_id),
       (SELECT count(*) FROM core.crashes c LEFT JOIN core.damage_category d ON d.damage_category_id = c.damage_category_id)
UNION ALL
SELECT 'secondary contributory_cause',
       (SELECT count(*) FROM core.crashes c JOIN core.contributory_cause s ON s.contributory_cause_id = c.sec_contributory_cause_id),
       (SELECT count(*) FROM core.crashes c LEFT JOIN core.contributory_cause s ON s.contributory_cause_id = c.sec_contributory_cause_id);


\echo '=== J2. Dimension rows that no crash uses (LEFT JOIN from the dimension side) ==='
-- WHAT     : labels in the dimension tables with zero crashes
-- TABLES   : core.weather_condition LEFT JOIN core.crashes
-- JOIN     : LEFT JOIN starting from the DIMENSION keeps labels without matching facts;
--            "c.crash_record_id IS NULL" finds them (classic anti-join pattern)
-- QUESTION : data exploration / quality - are there stale categories?
SELECT w.weather_condition_id, w.weather_condition_name
FROM core.weather_condition w
LEFT JOIN core.crashes c ON c.weather_condition_id = w.weather_condition_id
WHERE c.crash_record_id IS NULL;


\echo '=== V. The three questions from the saved views (sql/views.sql) ==='
SELECT day_name, crash_hour, crash_count, injury_crash_pct, injury_rate_rank
FROM analytics.v_q1_injury_rate_by_day_hour ORDER BY injury_rate_rank LIMIT 5;

SELECT prim_contributory_cause, crash_count, fatalities, severe_crashes_per_1000, severity_rank
FROM analytics.v_q2_cause_severity ORDER BY severity_rank LIMIT 5;

SELECT weather_condition, lighting_condition, crash_count, injury_crash_pct, over_1500_damage_pct, relative_injury_risk
FROM analytics.v_q3_weather_lighting_risk ORDER BY relative_injury_risk DESC LIMIT 5;
