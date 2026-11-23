# Data Dictionary – Chicago Traffic Crash Analytics

**Database:** `chicago_crashes` (PostgreSQL 16)  **Source:** City of Chicago Data Portal – *Traffic Crashes – Crashes* (`85ca-t3if`)  **DDL:** [`sql/schema.sql`](../sql/schema.sql) (Phase 1), [`sql/ingestion_runs.sql`](../sql/ingestion_runs.sql) (Phase 2), [`sql/phase3_schema.sql`](../sql/phase3_schema.sql) (Phase 3)  **Views:** [`sql/views.sql`](../sql/views.sql)  **ER diagram:** [`er_diagram.png`](er_diagram.png)

## 1. Overview

| Schema | Object | Type | Rows (target) | Purpose |
|---|---|---|---|---|
| `staging` | `crashes_raw` | table | ~1.1 M | Raw landing copy of the source. All columns `TEXT`, no constraints. |
| `staging` | `ingestion_runs` | table | 1 per run | **Phase 2.** Run log of the Python ingestion pipeline (status, timings, counts, checksum, error). |
| `staging` | `cleaning_runs` | table | 1 per run | **Phase 3.** Run log of the cleaning / load: raw, clean, rejected and duplicate counts, rows changed per rule. |
| `staging` | `crashes_rejected` | table | rejected rows | **Phase 3.** Quarantine: every raw row that was not loaded, with the rule id, reason and original values (JSON). |
| `staging` | `quality_check_results` | table | ~40 per run | **Phase 3.** PASS / FAIL / INFO of every post-load quality check. |
| `core` | `crashes` | table | ~1.1 M | One cleaned, typed row per crash. **Fact table** of the star schema. |
| `core` | `weather_condition` | lookup | 12 | Weather labels |
| `core` | `lighting_condition` | lookup | small | Lighting labels |
| `core` | `roadway_surface_condition` | lookup | small | Road-surface labels |
| `core` | `first_crash_type` | lookup | small | Type of first collision |
| `core` | `contributory_cause` | lookup | 40 | Cause labels (used for primary **and** secondary cause) |
| `core` | `damage_category` | lookup | 3 | Damage bands with numeric ranges (seeded in `schema.sql`) |
| `analytics` | `v_crashes_enriched` | view | – | Crashes joined to all lookups + helper flags |
| `analytics` | `v_q1_injury_rate_by_day_hour` | view | 168 | Answers Question 1 |
| `analytics` | `v_q2_cause_severity` | view | – | Answers Question 2 |
| `analytics` | `v_q3_weather_lighting_risk` | view | – | Answers Question 3 |
| `analytics` | `v_monthly_trend` | view | – | Monthly totals for dashboard trend charts |

Row counts for `staging`/`core` are targets based on the source (1,112,485 crashes on 12 Nov 2026; 1,115,182 on 21 Nov 2026). Phase 2 fills `staging.crashes_raw` and `staging.ingestion_runs`. Phase 3 (`python -m scripts.main transform`) cleans the raw rows in Python and fills `core` and the three Phase 3 audit tables; `staging.crashes_raw` is only read. The 12 weather labels, 40 primary-cause labels and 3 damage labels were verified with grouped API queries; the other lookup sizes will be confirmed after the first load.

### Relationships (entity–relationship summary)

```
core.weather_condition          1 ──< core.crashes.weather_condition_id
core.lighting_condition         1 ──< core.crashes.lighting_condition_id
core.roadway_surface_condition  1 ──< core.crashes.roadway_surface_condition_id
core.first_crash_type           1 ──< core.crashes.first_crash_type_id
core.contributory_cause         1 ──< core.crashes.prim_contributory_cause_id
core.contributory_cause         1 ──< core.crashes.sec_contributory_cause_id
core.damage_category            1 ──< core.crashes.damage_category_id
staging.crashes_raw.crash_record_id ·····> core.crashes.crash_record_id   (logical, via the ETL; no FK)
staging.crashes_raw.crash_record_id ·····> staging.crashes_rejected.crash_record_id (logical; rejected rows)
staging.cleaning_runs          1 ──< staging.crashes_rejected.run_id   (FK, ON DELETE CASCADE)
```

All relationships are **one-to-many**: one lookup row describes many crashes. Foreign keys are nullable because the source sometimes leaves a category empty. The raw table has no FK on purpose: the raw layer stays an unchanged copy of the source (no constraints, no cleaning). Check RC04 proves the logical link instead: every raw id is in `core.crashes` or in `staging.crashes_rejected`.

### Normalization notes

- **1NF:** every column holds one atomic value. The source `LOCATION` column (a `POINT` that repeats latitude and longitude) is not stored in `core`; it can be rebuilt from `latitude` and `longitude`.
- **2NF:** `core.crashes` has a single-column primary key (`crash_record_id`), so there are no partial dependencies.
- **3NF:** repeated text labels used in analysis (weather, lighting, road surface, first crash type, causes, damage) are moved to lookup tables. This removes update anomalies (a label is fixed in one place) and saves space on ~1.1 M rows.
- **Deliberate denormalization:** `crash_hour`, `crash_day_of_week` and `crash_month` can be computed from `crash_date`, but they are kept because the source publishes them and dashboards group by them often. Check `NR08` in `quality_checks.sql` confirms they agree with `crash_date` (it was `B05` in Phase 1). Low-value descriptive labels (e.g. `alignment`, `road_defect`) stay as `VARCHAR` columns (degenerate dimensions) to avoid unnecessary tables.
- **Future extension:** the related portal datasets *Traffic Crashes – People* (`u6pd-qa9d`) and *Traffic Crashes – Vehicles* (`68nd-jvt3`) share `crash_record_id` and can be added later as child tables with a foreign key to `core.crashes`.

---

## 2. `staging.crashes_raw`

Raw copy of the source. Each of the 49 published source columns has a `TEXT` column with the same name in lowercase (the CSV export uses UPPERCASE headers). Two metadata columns are added:

| Column | Type | Description |
|---|---|---|
| *49 source columns* | `TEXT` | Exact source values, not cleaned. One exception: the CSV header `NOT_RIGHT_OF_WAY_I` is called `private_property_i` in the API; we store it as `not_right_of_way_i`. |
| `_source_file` | `TEXT` | File name or API URL the row came from (lineage). |
| `_loaded_at` | `TIMESTAMPTZ` | Load time, default `now()`. |

**Phase 2 loading rules** (`scripts/load_staging.py`): CSV columns are matched to table columns **by header name** (the export order differs from the table order). Values are copied unchanged; an empty CSV field is stored as `NULL`. Each run replaces the whole table in one transaction (full refresh), so `_source_file` and `_loaded_at` are the same for all rows of a snapshot.

---

## 2b. `staging.ingestion_runs` (Phase 2)

One row per pipeline run. DDL: [`sql/ingestion_runs.sql`](../sql/ingestion_runs.sql). Written by `scripts/database.py`.

| Column | Type | Description |
|---|---|---|
| `run_id` | `TEXT` **PK** | UTC start time + random part, e.g. `20261121T094512Z-3f9a1c`. Also part of the landing file name. |
| `command` | `TEXT` | `run`, `load`, `profile` or `check` |
| `status` | `TEXT` | `RUNNING`, `SUCCESS` or `FAILED` (CHECK constraint) |
| `started_at` / `finished_at` | `TIMESTAMPTZ` | Start and end of the run |
| `duration_seconds` | `NUMERIC(10,1)` | Run time |
| `source_url` | `TEXT` | CSV export URL |
| `source_status` | `TEXT` | Result of the API pre-flight check |
| `source_row_count` | `BIGINT` | Row count reported by the API at the start |
| `source_file` | `TEXT` | Landing file name in `data/raw` (= `_source_file`) |
| `file_bytes` / `file_sha256` | `BIGINT` / `TEXT` | Size and SHA-256 checksum of the untouched landing file |
| `records_fetched` | `BIGINT` | Records in the landing file |
| `rows_loaded` | `BIGINT` | Rows in `staging.crashes_raw` after the load |
| `rows_replaced` | `BIGINT` | Rows of the previous snapshot |
| `error_message` | `TEXT` | Error type and message if the run failed |

---

## 3. `core.crashes`

**Primary key:** `crash_record_id`  **Grain:** one row per crash report.

| # | Column | PostgreSQL type | Null? | Key / rule | Source column | Description |
|---|---|---|---|---|---|---|
| 1 | `crash_record_id` | `VARCHAR(128)` | NO | **PK** | CRASH_RECORD_ID | Unique crash ID. Also links to the People and Vehicles datasets. |
| 2 | `crash_date` | `TIMESTAMP` | NO | indexed | CRASH_DATE | Date and time of the crash (local Chicago time, no time zone in source). |
| 3 | `crash_date_est_i` | `BOOLEAN` | yes | | CRASH_DATE_EST_I | TRUE if the crash date was estimated (crash reported at a police station days later). |
| 4 | `date_police_notified` | `TIMESTAMP` | yes | Phase 3: CHECK ≥ `crash_date` | DATE_POLICE_NOTIFIED | When police were notified. |
| 5 | `crash_hour` | `SMALLINT` | NO (Phase 3) | CHECK 0–23 | CRASH_HOUR | Hour part of `crash_date` (recomputed by cleaning rule V12 when the source disagrees). |
| 6 | `crash_day_of_week` | `SMALLINT` | NO (Phase 3) | CHECK 1–7 | CRASH_DAY_OF_WEEK | Day of week, **1 = Sunday** … 7 = Saturday (source coding). |
| 7 | `crash_month` | `SMALLINT` | NO (Phase 3) | CHECK 1–12 | CRASH_MONTH | Month part of `crash_date`. |
| 8 | `crash_year` | `SMALLINT` | – | generated | (derived) | `EXTRACT(YEAR FROM crash_date)`, stored generated column. |
| 9 | `weather_condition_id` | `SMALLINT` | yes | **FK** → `weather_condition` | WEATHER_CONDITION | Weather at the time of crash. |
| 10 | `lighting_condition_id` | `SMALLINT` | yes | **FK** → `lighting_condition` | LIGHTING_CONDITION | Light condition (daylight, darkness, dusk…). |
| 11 | `roadway_surface_condition_id` | `SMALLINT` | yes | **FK** → `roadway_surface_condition` | ROADWAY_SURFACE_COND | Road surface (dry, wet, snow…). |
| 12 | `first_crash_type_id` | `SMALLINT` | yes | **FK** → `first_crash_type` | FIRST_CRASH_TYPE | Type of first collision (rear end, angle, pedestrian…). |
| 13 | `prim_contributory_cause_id` | `SMALLINT` | yes | **FK** → `contributory_cause` | PRIM_CONTRIBUTORY_CAUSE | Main cause, as judged by the reporting officer. |
| 14 | `sec_contributory_cause_id` | `SMALLINT` | yes | **FK** → `contributory_cause` | SEC_CONTRIBUTORY_CAUSE | Secondary cause. |
| 15 | `damage_category_id` | `SMALLINT` | yes | **FK** → `damage_category` | DAMAGE | Estimated damage band (field observation). |
| 16 | `crash_type` | `VARCHAR(50)` | yes | | CRASH_TYPE | Overall category: injury and/or tow vs. no injury / drive away. |
| 17 | `report_type` | `VARCHAR(50)` | yes | | REPORT_TYPE | Administrative report type (on scene, desk report…). |
| 18 | `traffic_control_device` | `VARCHAR(100)` | yes | | TRAFFIC_CONTROL_DEVICE | Traffic control at the location (signal, stop sign…). |
| 19 | `device_condition` | `VARCHAR(100)` | yes | | DEVICE_CONDITION | Whether the control device was working. |
| 20 | `trafficway_type` | `VARCHAR(100)` | yes | | TRAFFICWAY_TYPE | Road layout (divided, one-way, intersection type…). |
| 21 | `alignment` | `VARCHAR(100)` | yes | | ALIGNMENT | Road alignment (straight and level, curve…). |
| 22 | `road_defect` | `VARCHAR(100)` | yes | | ROAD_DEFECT | Road defects (none, ruts, debris…). |
| 23 | `most_severe_injury` | `VARCHAR(50)` | yes | | MOST_SEVERE_INJURY | Worst injury in the crash. |
| 24 | `work_zone_type` | `VARCHAR(50)` | yes | | WORK_ZONE_TYPE | Type of work zone, if any. |
| 25 | `posted_speed_limit` | `SMALLINT` | yes | CHECK ≥ 0; Phase 3: 5–70, multiple of 5 | POSTED_SPEED_LIMIT | Posted speed limit (mph). |
| 26 | `lane_cnt` | `INTEGER` | yes | Phase 3: CHECK 0–12 | LANE_CNT | Number of through lanes (often missing; values above 12 are set to NULL by rule V09, check NR04). |
| 27 | `num_units` | `SMALLINT` | yes | CHECK ≥ 0; Phase 3: ≥ 1 | NUM_UNITS | Number of units (vehicles, pedestrians, cyclists) involved. |
| 28 | `intersection_related_i` | `BOOLEAN` | yes | | INTERSECTION_RELATED_I | Crash related to an intersection. |
| 29 | `not_right_of_way_i` | `BOOLEAN` | yes | | NOT_RIGHT_OF_WAY_I (API: `private_property_i`) | Crash began outside the public right-of-way. |
| 30 | `hit_and_run_i` | `BOOLEAN` | yes | | HIT_AND_RUN_I | A driver left the scene. |
| 31 | `photos_taken_i` | `BOOLEAN` | yes | | PHOTOS_TAKEN_I | Police took photos. |
| 32 | `statements_taken_i` | `BOOLEAN` | yes | | STATEMENTS_TAKEN_I | Statements were taken. |
| 33 | `dooring_i` | `BOOLEAN` | yes | | DOORING_I | Cyclist hit by an opening car door. |
| 34 | `work_zone_i` | `BOOLEAN` | yes | | WORK_ZONE_I | Crash in a work zone. |
| 35 | `workers_present_i` | `BOOLEAN` | yes | | WORKERS_PRESENT_I | Workers present in the work zone. |
| 36 | `injuries_total` | `SMALLINT` | yes | CHECK ≥ 0 | INJURIES_TOTAL | People injured (fatal + incapacitating + non-incapacitating + reported-not-evident). |
| 37 | `injuries_fatal` | `SMALLINT` | yes | CHECK ≥ 0 | INJURIES_FATAL | Fatal injuries. |
| 38 | `injuries_incapacitating` | `SMALLINT` | yes | CHECK ≥ 0 | INJURIES_INCAPACITATING | Incapacitating (serious) injuries. |
| 39 | `injuries_non_incapacitating` | `SMALLINT` | yes | CHECK ≥ 0 | INJURIES_NON_INCAPACITATING | Non-incapacitating injuries. |
| 40 | `injuries_reported_not_evident` | `SMALLINT` | yes | CHECK ≥ 0 | INJURIES_REPORTED_NOT_EVIDENT | Injuries reported but not visible. |
| 41 | `injuries_no_indication` | `SMALLINT` | yes | CHECK ≥ 0 | INJURIES_NO_INDICATION | People with no sign of injury. |
| 42 | `injuries_unknown` | `SMALLINT` | yes | CHECK ≥ 0 | INJURIES_UNKNOWN | People with unknown injury status. |
| 43 | `street_no` | `INTEGER` | yes | | STREET_NO | Street address number. |
| 44 | `street_direction` | `VARCHAR(2)` | yes | Phase 3: CHECK N/S/E/W | STREET_DIRECTION | Street direction (N, S, E, W). |
| 45 | `street_name` | `VARCHAR(100)` | yes | | STREET_NAME | Street name. |
| 46 | `beat_of_occurrence` | `SMALLINT` | yes | | BEAT_OF_OCCURRENCE | Chicago Police beat. |
| 47 | `latitude` | `NUMERIC(9,6)` | yes | CHECK −90…90; Phase 3: 41.6–42.1 | LATITUDE | Latitude derived from the reported address. |
| 48 | `longitude` | `NUMERIC(9,6)` | yes | CHECK −180…180; Phase 3: −88.0 to −87.5 | LONGITUDE | Longitude derived from the reported address. |
| 49 | `idot_control_no` | `VARCHAR(50)` | yes | | IDOT_CONTROL_NO | Illinois DOT control number (added to the source in May 2026). |
| 50 | `_loaded_at` | `TIMESTAMPTZ` | NO | default `now()` | (pipeline) | When the row was written to `core`. |

Source column `LOCATION` (point) is intentionally not stored in `core` (see normalization notes).

**Indexes:** `crash_date`, `crash_year`, (`crash_day_of_week`, `crash_hour`), and every lookup foreign key (Phase 3 added the two that were missing: `first_crash_type_id`, `sec_contributory_cause_id`).

**Phase 3 constraints** (all in [`sql/phase3_schema.sql`](../sql/phase3_schema.sql), added only if missing, so the file can run many times): `chk_speed_limit_valid`, `chk_lane_cnt_range`, `chk_num_units_min`, `chk_police_after_crash`, `chk_chicago_latitude`, `chk_chicago_longitude`, `chk_street_direction`, and `NOT NULL` on `crash_hour`, `crash_day_of_week`, `crash_month`. The reasons for each limit are in [`DATA_QUALITY.md`](../DATA_QUALITY.md).

**How it is filled:** `sql/transformations.sql`, step `load_fact`: `TRUNCATE` + `INSERT ... SELECT` from the cleaned temp table with `LEFT JOIN`s to the dimensions (label → id), inside the same transaction as the quality checks.

---

## 4. Lookup tables

### `core.weather_condition`, `core.lighting_condition`, `core.roadway_surface_condition`, `core.first_crash_type`

All four have the same structure:

| Column | Type | Key | Description |
|---|---|---|---|
| `<name>_id` | `SMALLINT GENERATED ALWAYS AS IDENTITY` | **PK** | Surrogate key |
| `<name>_name` | `VARCHAR(100)` | UNIQUE, NOT NULL; Phase 3: CHECK `= upper(btrim(name))` | Source label after trimming and upper-casing (rule V02 upper case, V01 spaces), e.g. `CLEAR`, `RAIN`, `UNKNOWN` |

Verified weather labels (12): `CLEAR`, `RAIN`, `UNKNOWN`, `SNOW`, `CLOUDY/OVERCAST`, `OTHER`, `FREEZING RAIN/DRIZZLE`, `FOG/SMOKE/HAZE`, `SLEET/HAIL`, `BLOWING SNOW`, `SEVERE CROSS WIND GATE`, `BLOWING SAND, SOIL, DIRT` (one label with commas). Check CV04 warns when a new label appears.

Rows are added by `sql/transformations.sql` (step `load_dimensions`) with `INSERT ... ON CONFLICT DO NOTHING`, so existing ids never change between runs.

### `core.contributory_cause`

| Column | Type | Key | Description |
|---|---|---|---|
| `contributory_cause_id` | `SMALLINT IDENTITY` | **PK** | Surrogate key |
| `contributory_cause_name` | `VARCHAR(150)` | UNIQUE, NOT NULL; Phase 3: CHECK clean label | Cause label, e.g. `FAILING TO YIELD RIGHT-OF-WAY` |
| `is_undetermined` | `BOOLEAN` | NOT NULL, default FALSE | TRUE for labels with no real cause (`UNABLE TO DETERMINE`, `NOT APPLICABLE`). Set by the load step; check CV01. Used to exclude them in Question 2. |

Filled from the **union** of the primary and the secondary cause labels, because both foreign keys point to this table (role-playing dimension).

### `core.damage_category` (seeded)

| Column | Type | Key | Description |
|---|---|---|---|
| `damage_category_id` | `SMALLINT` | **PK** | 1, 2, 3 |
| `damage_category_name` | `VARCHAR(50)` | UNIQUE | Exact source label |
| `min_usd` | `NUMERIC(10,2)` | | Lower bound of the band |
| `max_usd` | `NUMERIC(10,2)` | | Upper bound (NULL = no limit) |
| `sort_order` | `SMALLINT` | UNIQUE | Order for charts |

| id | name | min_usd | max_usd | Crashes in source (12 Nov 2026) |
|---|---|---|---|---|
| 1 | `$500 OR LESS` | 0.00 | 500.00 | 120,525 |
| 2 | `$501 - $1,500` | 501.00 | 1,500.00 | 270,172 |
| 3 | `OVER $1,500` | 1,500.01 | – | 721,788 |

---

## 5. Analytics views

| View | Grain | Main columns |
|---|---|---|
| `v_crashes_enriched` | 1 row per crash | lookup labels, `day_name`, `is_injury_crash` (injuries_total > 0), `is_severe_crash` (fatal + incapacitating > 0), `in_analysis_window` (2018-01-01 ≤ date < 2026-01-01) |
| `v_q1_injury_rate_by_day_hour` | day × hour (168) | `crash_count`, `injury_crash_count`, `injury_crash_pct`, `severe_crashes_per_1000`, `injury_rate_rank` |
| `v_q2_cause_severity` | 1 row per primary cause (≥ 1,000 crashes) | `crash_count`, `fatalities`, `incapacitating_injuries`, `injury_crash_pct`, `severe_crashes_per_1000`, `severity_rank` |
| `v_q3_weather_lighting_risk` | weather × lighting (≥ 500 crashes) | `crash_count`, `injury_crash_pct`, `over_1500_damage_pct`, `relative_injury_risk` (1.00 = average) |
| `v_monthly_trend` | 1 row per month (from Sept 2017) | `crash_count`, `injury_crash_count`, `people_injured`, `fatalities` |

---

## 6. Phase 3 audit tables (`staging`)

DDL: [`sql/phase3_schema.sql`](../sql/phase3_schema.sql). Written by `scripts/transformation.py`, `scripts/load_core.py` and `scripts/quality_checks.py`. They make every cleaning decision traceable; the raw table itself is never changed.

### `staging.cleaning_runs`

| Column | Type | Key / rule | Description |
|---|---|---|---|
| `run_id` | `TEXT` | **PK** | UTC start time + random part, e.g. `20261121T150102Z-a1b2c3` |
| `status` | `TEXT` | NOT NULL, CHECK `RUNNING` / `SUCCESS` / `FAILED` | Run status. A `RUNNING` row left by a crashed run is closed as `FAILED` by the next run. |
| `failed_step` | `TEXT` | | `cleaning`, `pre_load_validation`, `load`, `quality_checks` or `analytics` |
| `started_at` / `finished_at` | `TIMESTAMPTZ` | `started_at` NOT NULL | Start and end of the run |
| `duration_seconds` | `NUMERIC(10,1)` | | Run time |
| `raw_source_file` / `raw_loaded_at` | `TEXT` / `TIMESTAMPTZ` | | Which raw snapshot was cleaned (`_source_file`, `_loaded_at` of `staging.crashes_raw`); used by check RC06 |
| `raw_rows` | `BIGINT` | CHECK ≥ 0 | Rows read from `staging.crashes_raw` |
| `clean_rows` | `BIGINT` | CHECK ≥ 0 | Rows loaded into `core.crashes` |
| `rejected_rows` | `BIGINT` | CHECK ≥ 0 | Rows written to `staging.crashes_rejected` (includes removed duplicates) |
| `duplicate_rows_removed` | `BIGINT` | CHECK ≥ 0 | Part of `rejected_rows` removed by rules C03 / C04 |
| `rule_counts` | `JSONB` | | `{"rejected": {rule: rows}, "fixed": {rule: values changed}}`, e.g. `{"rejected": {"C05_INVALID_CRASH_DATE": 2}, "fixed": {"V08_SPEED_INVALID": 4}}` (example shape, not real counts). Per-column details are in `docs/cleaning_report.json`. |
| `quality_failed` / `quality_warnings` | `INTEGER` | | Number of failed MANDATORY checks / failed WARNING checks |
| `error_message` | `TEXT` | | Error type and message if the run failed |
| – | – | CHECK `chk_cleaning_counts` | `raw_rows = clean_rows + rejected_rows` (every raw row is either loaded or rejected) |

### `staging.crashes_rejected`

| Column | Type | Key / rule | Description |
|---|---|---|---|
| `run_id` | `TEXT` | **PK** part, **FK** → `cleaning_runs.run_id` (ON DELETE CASCADE) | Run that rejected the row |
| `raw_row_number` | `BIGINT` | **PK** part | Position of the row in the ordered raw read of that run |
| `crash_record_id` | `TEXT` | indexed | Raw id (NULL when the raw row had none) |
| `rule_id` | `TEXT` | NOT NULL | Rejecting rule, `C01` … `C06` (see [`DATA_QUALITY.md`](../DATA_QUALITY.md)) |
| `reason` | `TEXT` | NOT NULL | Readable reason, e.g. the bad date value |
| `raw_record` | `JSONB` | NOT NULL | The raw values of the row, unchanged |

The rejected rows of every run are kept in the database (`CLEAN_KEEP_FILES` only limits the CSV files in `data/clean`). Deleting a row of `cleaning_runs` also deletes its rejected rows (ON DELETE CASCADE).

### `staging.quality_check_results`

| Column | Type | Key / rule | Description |
|---|---|---|---|
| `run_id` | `TEXT` | **PK** part | Transform run id, or the id of a manual / bad-data test run (so no FK) |
| `context` | `TEXT` | NOT NULL | `transform-gate`, `manual` or `bad-data-test` |
| `check_id` | `TEXT` | **PK** part | e.g. `PK01`, `FK03`, `NL07`, `RC01` |
| `category` / `check_name` | `TEXT` | NOT NULL | Category (A–F) and readable rule |
| `severity` | `TEXT` | CHECK `MANDATORY` / `WARNING` / `INFO` | MANDATORY fails stop the pipeline |
| `measured` / `threshold` / `unit` | `NUMERIC` / `NUMERIC` / `TEXT` | | Measured value, allowed maximum, unit (`rows`, `%`) |
| `status` | `TEXT` | CHECK `PASS` / `FAIL` / `INFO` | `PASS` when `measured <= threshold` |
| `checked_at` | `TIMESTAMPTZ` | default `now()` | When the check ran |
