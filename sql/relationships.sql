-- =============================================================================
-- Chicago Traffic Crash Analytics - show keys, relationships and row counts
-- (for the live demo: "show populated tables, PK/FK relationships, Raw vs Clean")
--
-- Run: docker compose exec postgres psql -f /sql/relationships.sql
-- Read-only. The keys themselves are defined in sql/schema.sql (Phase 1) and
-- sql/phase3_schema.sql (Phase 3 constraints + audit tables).
-- =============================================================================

\echo '=== 1. Primary keys of the relational model ==='
SELECT tc.table_schema || '.' || tc.table_name AS table_name,
       string_agg(kcu.column_name, ', ' ORDER BY kcu.ordinal_position) AS primary_key
FROM information_schema.table_constraints tc
JOIN information_schema.key_column_usage kcu
  ON kcu.constraint_name = tc.constraint_name AND kcu.table_schema = tc.table_schema
WHERE tc.constraint_type = 'PRIMARY KEY' AND tc.table_schema IN ('core', 'staging')
GROUP BY tc.table_schema, tc.table_name
ORDER BY 1;

\echo '=== 2. Foreign keys: child column -> parent table (all are many-to-one, N:1) ==='
SELECT con.conrelid::regclass                         AS child_table,
       att.attname                                    AS child_column,
       con.confrelid::regclass                        AS parent_table,
       patt.attname                                   AS parent_column,
       con.conname                                    AS constraint_name
FROM pg_constraint con
JOIN pg_attribute att  ON att.attrelid  = con.conrelid  AND att.attnum  = con.conkey[1]
JOIN pg_attribute patt ON patt.attrelid = con.confrelid AND patt.attnum = con.confkey[1]
WHERE con.contype = 'f'
  AND con.connamespace IN ('core'::regnamespace, 'staging'::regnamespace)
ORDER BY 1, 2;

\echo '=== 3. CHECK and UNIQUE constraints on the core tables ==='
SELECT con.conrelid::regclass AS table_name, con.conname AS constraint_name,
       CASE con.contype WHEN 'c' THEN 'CHECK' WHEN 'u' THEN 'UNIQUE' END AS type,
       pg_get_constraintdef(con.oid) AS definition
FROM pg_constraint con
WHERE con.contype IN ('c', 'u') AND con.connamespace = 'core'::regnamespace
ORDER BY 1, 2;

\echo '=== 4. Row counts: raw layer vs clean model ==='
SELECT 'staging.crashes_raw (raw, untouched)' AS table_name, count(*) AS rows FROM staging.crashes_raw
UNION ALL SELECT 'core.crashes (clean fact)',          count(*) FROM core.crashes
UNION ALL SELECT 'staging.crashes_rejected (all runs)', count(*) FROM staging.crashes_rejected
UNION ALL SELECT 'core.weather_condition',             count(*) FROM core.weather_condition
UNION ALL SELECT 'core.lighting_condition',            count(*) FROM core.lighting_condition
UNION ALL SELECT 'core.roadway_surface_condition',     count(*) FROM core.roadway_surface_condition
UNION ALL SELECT 'core.first_crash_type',              count(*) FROM core.first_crash_type
UNION ALL SELECT 'core.contributory_cause',            count(*) FROM core.contributory_cause
UNION ALL SELECT 'core.damage_category',               count(*) FROM core.damage_category;

\echo '=== 5. Raw vs clean reconciliation of the last transform runs ==='
SELECT run_id, status, raw_rows, clean_rows, rejected_rows, duplicate_rows_removed,
       raw_rows - clean_rows - rejected_rows AS unexplained_rows,      -- must be 0
       round(100.0 * rejected_rows / NULLIF(raw_rows, 0), 3) AS rejected_pct,
       failed_step
FROM staging.cleaning_runs
ORDER BY started_at DESC
LIMIT 5;

\echo '=== 6. Why rows were rejected (last successful run) ==='
SELECT j.rule_id, j.reason, count(*) AS rows
FROM staging.crashes_rejected j
WHERE j.run_id = (SELECT run_id FROM staging.cleaning_runs WHERE status = 'SUCCESS' ORDER BY started_at DESC LIMIT 1)
GROUP BY j.rule_id, j.reason
ORDER BY rows DESC;

\echo '=== 7. Cardinality example: one damage category -> many crashes (1:N) ==='
SELECT d.damage_category_id, d.damage_category_name, count(c.crash_record_id) AS crashes
FROM core.damage_category d
LEFT JOIN core.crashes c ON c.damage_category_id = d.damage_category_id
GROUP BY d.damage_category_id, d.damage_category_name
ORDER BY d.damage_category_id;
