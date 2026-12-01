# Quality Report - last transform run (Scenario A: clean data)

> Generated automatically by `scripts/quality_checks.py`. Rules and thresholds: [DATA_QUALITY.md](../DATA_QUALITY.md).

- **Run id:** `20261201T125915Z-91ab3e`
- **Checked:** 2026-12-01T13:05:38+00:00 on search_path `core, staging, public` (transform-gate)
- **Overall:** PASS - all mandatory checks passed (0 mandatory FAIL, 0 warning(s))

| Check | Category | Rule | Severity | Measured | Allowed | Unit | Status |
|---|---|---|---|---:|---:|---|---|
| CV01 | F. Categories | is_undetermined is TRUE exactly for UNABLE TO DETERMINE / NOT APPLICABLE (Q2) | MANDATORY | 0 | <= 0 | rows | PASS |
| CV02 | F. Categories | dimension labels are trimmed and upper case (one spelling per category) | MANDATORY | 0 | <= 0 | rows | PASS |
| CV03 | F. Categories | damage_category still has exactly the 3 official bands | MANDATORY | 0 | <= 0 | rows difference | PASS |
| CV04 | F. Categories | weather labels outside the 12 verified in Phase 1 (new label = review it) | WARNING | 0 | <= 0 | labels | PASS |
| FK01 | B. Foreign key | every weather_condition_id exists in weather_condition | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK02 | B. Foreign key | every lighting_condition_id exists in lighting_condition | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK03 | B. Foreign key | every roadway_surface_condition_id exists in roadway_surface_condition | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK04 | B. Foreign key | every first_crash_type_id exists in first_crash_type | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK05 | B. Foreign key | every prim_contributory_cause_id exists in contributory_cause | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK06 | B. Foreign key | every sec_contributory_cause_id exists in contributory_cause | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK07 | B. Foreign key | every damage_category_id exists in damage_category | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK08 | B. Foreign key | no dimension table is empty (6 dimensions) | MANDATORY | 0 | <= 0 | empty tables | PASS |
| FK09 | B. Foreign key | every category label found its dimension row (load-time) | MANDATORY | 0 | <= 0 | unmapped labels | PASS |
| IN01 | E. Raw vs clean | raw rows in staging.crashes_raw | INFO | 1,117,933 |  | rows | INFO |
| IN02 | E. Raw vs clean | clean rows loaded into crashes | INFO | 1,117,933 |  | rows | INFO |
| IN03 | E. Raw vs clean | rejected rows of the latest run (incl. duplicates) | INFO | 0 |  | rows | INFO |
| NL01 | C. Null threshold | crash_date is never NULL (required for all questions) | MANDATORY | 0 | <= 0 | % NULL | PASS |
| NL02 | C. Null threshold | crash_hour / day_of_week / month never NULL (Q1) | MANDATORY | 0 | <= 0 | % NULL | PASS |
| NL03 | C. Null threshold | injuries_total NULL <= 1% (Q1, Q2, Q3) | MANDATORY | 0.2148 | <= 1 | % NULL | PASS |
| NL04 | C. Null threshold | prim_contributory_cause_id NULL <= 1% (Q2) | MANDATORY | 0 | <= 1 | % NULL | PASS |
| NL05 | C. Null threshold | weather_condition_id NULL <= 1% (Q3) | MANDATORY | 0 | <= 1 | % NULL | PASS |
| NL06 | C. Null threshold | lighting_condition_id NULL <= 1% (Q3) | MANDATORY | 0 | <= 1 | % NULL | PASS |
| NL07 | C. Null threshold | damage_category_id NULL <= 1% (Q3) | MANDATORY | 0 | <= 1 | % NULL | PASS |
| NL08 | C. Null threshold | latitude/longitude NULL <= 2% (maps only, not the 3 questions) | WARNING | 0.7935 | <= 2 | % NULL | PASS |
| NR01 | D. Numeric range | no negative counts (injuries, units, lanes, speed, street no.) | MANDATORY | 0 | <= 0 | rows | PASS |
| NR02 | D. Numeric range | hour 0-23, day of week 1-7, month 1-12 | MANDATORY | 0 | <= 0 | rows | PASS |
| NR03 | D. Numeric range | posted_speed_limit is a multiple of 5 between 5 and 70 | MANDATORY | 0 | <= 0 | rows | PASS |
| NR04 | D. Numeric range | lane_cnt between 0 and 12 | MANDATORY | 0 | <= 0 | rows | PASS |
| NR05 | D. Numeric range | num_units at least 1 | MANDATORY | 0 | <= 0 | rows | PASS |
| NR06 | D. Numeric range | coordinates inside the Chicago area (lat 41.6-42.1, lon -88.0 to -87.5) | MANDATORY | 0 | <= 0 | rows | PASS |
| NR07 | D. Numeric range | crash_date is not in the future | MANDATORY | 0 | <= 0 | rows | PASS |
| NR08 | D. Numeric range | hour / day of week / month agree with crash_date | MANDATORY | 0 | <= 0 | rows | PASS |
| NR09 | D. Numeric range | police notified on or after the crash | MANDATORY | 0 | <= 0 | rows | PASS |
| NR10 | D. Numeric range | injuries_total equals the sum of its 4 parts (source issue, reported only) | WARNING | 0 | <= 0 | rows | PASS |
| PK01 | A. Primary key | crashes.crash_record_id has no duplicates | MANDATORY | 0 | <= 0 | rows | PASS |
| PK02 | A. Primary key | crashes.crash_record_id is never NULL or empty | MANDATORY | 0 | <= 0 | rows | PASS |
| PK03 | A. Primary key | dimension tables have no duplicate id or label | MANDATORY | 0 | <= 0 | rows | PASS |
| RC01 | E. Raw vs clean | raw rows = clean rows + rejected rows (latest run) | MANDATORY | 0 | <= 0 | rows difference | PASS |
| RC02 | E. Raw vs clean | rows in crashes = clean rows of the latest run | MANDATORY | 0 | <= 0 | rows difference | PASS |
| RC03 | E. Raw vs clean | every rejected row is recorded in crashes_rejected with a reason | MANDATORY | 0 | <= 0 | rows difference | PASS |
| RC04 | E. Raw vs clean | every raw crash_record_id is either in crashes or in crashes_rejected | MANDATORY | 0 | <= 0 | untraceable ids | PASS |
| RC05 | E. Raw vs clean | rejected rows <= 1% of raw rows | MANDATORY | 0 | <= 1 | % of raw | PASS |
| RC06 | E. Raw vs clean | the fact table was built from the raw snapshot now in staging | MANDATORY | 0 | <= 0 | mismatch | PASS |
