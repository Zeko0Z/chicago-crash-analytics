# Bad-Data Test Report - Scenario B (expected result: FAIL and HALT)

> Generated automatically by `scripts/quality_checks.py`. Rules and thresholds: [DATA_QUALITY.md](../DATA_QUALITY.md).

- **Run id:** `20261123T061939Z-abfdb6`
- **Checked:** 2026-11-23T06:19:41+00:00 on search_path `qa_test` (bad-data-test)
- **Overall:** FAIL - pipeline halted (4 mandatory FAIL, 1 warning(s))

| Check | Category | Rule | Severity | Measured | Allowed | Unit | Status |
|---|---|---|---|---:|---:|---|---|
| CV01 | F. Categories | is_undetermined is TRUE exactly for UNABLE TO DETERMINE / NOT APPLICABLE (Q2) | MANDATORY | 0 | <= 0 | rows | PASS |
| CV02 | F. Categories | dimension labels are trimmed and upper case (one spelling per category) | MANDATORY | 0 | <= 0 | rows | PASS |
| CV03 | F. Categories | damage_category still has exactly the 3 official bands | MANDATORY | 0 | <= 0 | rows difference | PASS |
| CV04 | F. Categories | weather labels outside the 12 verified in Phase 1 (new label = review it) | WARNING | 0 | <= 0 | labels | PASS |
| FK01 | B. Foreign key | every weather_condition_id exists in weather_condition | MANDATORY | 1 | <= 0 | orphan rows | **FAIL** |
| FK02 | B. Foreign key | every lighting_condition_id exists in lighting_condition | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK03 | B. Foreign key | every roadway_surface_condition_id exists in roadway_surface_condition | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK04 | B. Foreign key | every first_crash_type_id exists in first_crash_type | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK05 | B. Foreign key | every prim_contributory_cause_id exists in contributory_cause | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK06 | B. Foreign key | every sec_contributory_cause_id exists in contributory_cause | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK07 | B. Foreign key | every damage_category_id exists in damage_category | MANDATORY | 0 | <= 0 | orphan rows | PASS |
| FK08 | B. Foreign key | no dimension table is empty (6 dimensions) | MANDATORY | 0 | <= 0 | empty tables | PASS |
| IN01 | E. Raw vs clean | raw rows in staging.crashes_raw | INFO | 1,000 |  | rows | INFO |
| IN02 | E. Raw vs clean | clean rows loaded into crashes | INFO | 1,001 |  | rows | INFO |
| IN03 | E. Raw vs clean | rejected rows of the latest run (incl. duplicates) | INFO | 0 |  | rows | INFO |
| NL01 | C. Null threshold | crash_date is never NULL (required for all questions) | MANDATORY | 0 | <= 0 | % NULL | PASS |
| NL02 | C. Null threshold | crash_hour / day_of_week / month never NULL (Q1) | MANDATORY | 0 | <= 0 | % NULL | PASS |
| NL03 | C. Null threshold | injuries_total NULL <= 1% (Q1, Q2, Q3) | MANDATORY | 0.0999 | <= 1 | % NULL | PASS |
| NL04 | C. Null threshold | prim_contributory_cause_id NULL <= 1% (Q2) | MANDATORY | 0 | <= 1 | % NULL | PASS |
| NL05 | C. Null threshold | weather_condition_id NULL <= 1% (Q3) | MANDATORY | 0 | <= 1 | % NULL | PASS |
| NL06 | C. Null threshold | lighting_condition_id NULL <= 1% (Q3) | MANDATORY | 0 | <= 1 | % NULL | PASS |
| NL07 | C. Null threshold | damage_category_id NULL <= 1% (Q3) | MANDATORY | 0 | <= 1 | % NULL | PASS |
| NL08 | C. Null threshold | latitude/longitude NULL <= 2% (maps only, not the 3 questions) | WARNING | 1.0989 | <= 2 | % NULL | PASS |
| NR01 | D. Numeric range | no negative counts (injuries, units, lanes, speed, street no.) | MANDATORY | 1 | <= 0 | rows | **FAIL** |
| NR02 | D. Numeric range | hour 0-23, day of week 1-7, month 1-12 | MANDATORY | 0 | <= 0 | rows | PASS |
| NR03 | D. Numeric range | posted_speed_limit is a multiple of 5 between 5 and 70 | MANDATORY | 0 | <= 0 | rows | PASS |
| NR04 | D. Numeric range | lane_cnt between 0 and 12 | MANDATORY | 0 | <= 0 | rows | PASS |
| NR05 | D. Numeric range | num_units at least 1 | MANDATORY | 0 | <= 0 | rows | PASS |
| NR06 | D. Numeric range | coordinates inside the Chicago area (lat 41.6-42.1, lon -88.0 to -87.5) | MANDATORY | 0 | <= 0 | rows | PASS |
| NR07 | D. Numeric range | crash_date is not in the future | MANDATORY | 0 | <= 0 | rows | PASS |
| NR08 | D. Numeric range | hour / day of week / month agree with crash_date | MANDATORY | 0 | <= 0 | rows | PASS |
| NR09 | D. Numeric range | police notified on or after the crash | MANDATORY | 0 | <= 0 | rows | PASS |
| NR10 | D. Numeric range | injuries_total equals the sum of its 4 parts (source issue, reported only) | WARNING | 1 | <= 0 | rows | WARN (logged, no halt) |
| PK01 | A. Primary key | crashes.crash_record_id has no duplicates | MANDATORY | 1 | <= 0 | rows | **FAIL** |
| PK02 | A. Primary key | crashes.crash_record_id is never NULL or empty | MANDATORY | 0 | <= 0 | rows | PASS |
| PK03 | A. Primary key | dimension tables have no duplicate id or label | MANDATORY | 0 | <= 0 | rows | PASS |
| RC01 | E. Raw vs clean | raw rows = clean rows + rejected rows (latest run) | MANDATORY | 0 | <= 0 | rows difference | PASS |
| RC02 | E. Raw vs clean | rows in crashes = clean rows of the latest run | MANDATORY | 1 | <= 0 | rows difference | **FAIL** |
| RC03 | E. Raw vs clean | every rejected row is recorded in crashes_rejected with a reason | MANDATORY | 0 | <= 0 | rows difference | PASS |
| RC04 | E. Raw vs clean | every raw crash_record_id is either in crashes or in crashes_rejected | MANDATORY | 0 | <= 0 | untraceable ids | PASS |
| RC05 | E. Raw vs clean | rejected rows <= 1% of raw rows | MANDATORY | 0 | <= 1 | % of raw | PASS |
| RC06 | E. Raw vs clean | the fact table was built from the raw snapshot now in staging | MANDATORY | 0 | <= 0 | mismatch | PASS |

## Planted errors

| Layer | Planted error | Caught by |
|---|---|---|
| B1 clean file | duplicate crash_record_id | P07 |
| B1 clean file | injuries_total = -3 | P06 |
| B1 clean file | damage = 'UNKNOWN DAMAGE' (no dimension row = invalid FK) | P06 |
| B1 clean file | crash_date empty | P04 |
| B2 qa_test | duplicate primary key | PK01 (+ RC02 row count) |
| B2 qa_test | injuries_total = -5 | NR01 |
| B2 qa_test | weather_condition_id = 9999 (orphan) | FK01 |

## B1 - Python pre-load validation (gate 1)

| Check | Status | Problems | Example |
|---|---|---:|---|
| P01 clean file exists and is not empty | PASS | 0 |  |
| P02 header has the expected 48 columns in order | PASS | 0 |  |
| P03 every record has 48 fields | PASS | 0 |  |
| P04 required fields are present | FAIL | 1 | line 42 (0002ca540ff9307e3c19bf64a2a47c5af805a280b303dede136e0e60e58ffc4ec4234ccba0b62f2c013e259dfdef479bbdfb93d1cd57830b608ad9cf067a19ff): crash_date is empty |
| P05 values convert to their PostgreSQL types | PASS | 0 |  |
| P06 values are inside their allowed domain | FAIL | 2 | line 22 (0001b63b9409d8ea92e55f3fcdf3db8df5a63608fa4a943169b777566839ff056b2a714f0db4d99d69f4af4fff5f1657f2d1b3400a58810856e75648a6122e0d): injuries_total='-3' outside 0..32767 |
| P07 crash_record_id is unique | FAIL | 1 | line 13: duplicate crash_record_id 000114309f7c89bf0eb6... |
| P08 row counts reconcile (raw = clean + rejected) | PASS | 0 |  |
| P09 rejected rows <= 1.0% of raw rows | PASS | 0 |  |
| P10 rejected-rows file is valid | PASS | 0 |  |

## B2 baseline before planting (control: must PASS)

- 39 PASS, 0 mandatory FAIL

## B3 - PostgreSQL constraints on a copy with the core constraints

| Attempt | Database answer |
|---|---|
| duplicate primary key | duplicate key value violates unique constraint "crashes_constrained_pkey" DETAIL: Key (crash_record_id)=(003c410fb97f488d5bad24e9a9c7674b220f1c8eac150604cfb7499 |
| negative injuries_total | new row for relation "crashes_constrained" violates check constraint "chk_injuries_non_negative" DETAIL: Failing row contains (qa-negative, 2016-01-03 14:00:00, |
| orphan foreign key | insert or update on table "crashes_constrained" violates foreign key constraint "crashes_constrained_weather_condition_id_fkey" DETAIL: Key (weather_condition_i |

## Safety

- Schema `qa_test` dropped after the test; production row counts and load times identical before/after.
