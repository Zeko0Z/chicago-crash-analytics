# DATA_QUALITY.md – Data Quality Rules, Thresholds and Failure Handling

**Project:** Chicago Traffic Crash Analytics · **Phase:** 3 · **Dataset:** City of Chicago *Traffic Crashes – Crashes* (`85ca-t3if`)

This document lists **every** quality rule in the project. For each rule it gives the implementation, the threshold, why that threshold was chosen, the expected behaviour, and what happens on failure. The real-data evidence comes from aggregate queries on the official Socrata API on **21 Nov 2026** (1,115,182 rows). The verified counts for **your** load are written automatically to `docs/cleaning_report.md` and `docs/quality_report.md` when you run the pipeline.

---

## 1. Four layers of defense

```
staging.crashes_raw (raw, untouched)
   │  LAYER 1  Python cleaning rules        scripts/cleaning.py        fix values / reject rows, count everything
   ▼
data/clean/*.csv
   │  LAYER 2  Gate 1: pre-load validation  scripts/validation.py      FAIL -> exit 2, database untouched
   ▼
one transaction: COPY -> dimensions -> fact
   │  LAYER 3  Gate 2: post-load SQL checks sql/quality_checks.sql     FAIL -> ROLLBACK, exit 3
   │  LAYER 4  PostgreSQL constraints       sql/schema.sql + phase3_schema.sql   PK / FK / CHECK / NOT NULL / UNIQUE
   ▼
COMMIT -> analytical views (downstream, only after a PASS)
```

| Layer | Where | When | On failure |
|---|---|---|---|
| 1 Cleaning rules | `scripts/cleaning.py` | while reading raw rows | the value is fixed or set to NULL, or the row is moved to `staging.crashes_rejected`; every change is counted |
| 2 Pre-load validation | `scripts/validation.py` | before any insert | `PreLoadValidationError`, **exit code 2**, nothing written to `core` |
| 3 Post-load SQL checks | `sql/quality_checks.sql` run by `scripts/quality_checks.py` | after the insert, **before COMMIT** | `QualityCheckError`, **ROLLBACK**, **exit code 3**, views not refreshed |
| 4 Database constraints | DDL | on every insert | PostgreSQL raises an error, the transaction rolls back, exit code 1 |

**Severity levels**
- **MANDATORY** — a FAIL halts the pipeline. These are rules that protect the three analytical questions or the integrity of the model.
- **WARNING** — logged as `[WARN]`, stored, and shown in the report. The pipeline continues. These are known source issues with no correct automatic fix.
- **INFO** — reconciliation numbers only.

**Threshold policy.** A threshold is never chosen "by feeling". It is one of three kinds:
1. **0** for rules that can never be violated after cleaning: keys, ranges, impossible values.
2. **The measured source rate plus a margin**, for completeness. The margin absorbs daily variation but still catches a broken load. A broken label mapping, for example, would make a column about 100 % NULL.
3. **A published standard:** MUTCD speed-limit steps, the Illinois 70 mph maximum, and the Chicago bounding box.

---

## 2. Layer 1 – Cleaning rules (`scripts/cleaning.py`)

**Principle.** A row is rejected only when it **cannot be loaded or analysed**: it has no primary key or no valid `crash_date`. Every other problem is fixed at **value level**, so the crash stays in the data. No row is dropped just because it contains NULLs.

### 2.1 Row rules (the row goes to `staging.crashes_rejected` with the rule id and the original values as JSON)

| Rule | Condition | Why | Real-data evidence (API, 21 Nov 2026) |
|---|---|---|---|
| `C01_MISSING_ID` | `crash_record_id` empty after trim | no primary key → cannot be stored or joined | id is 100 % filled → expected 0 |
| `C02_ID_TOO_LONG` | id longer than 128 characters | `VARCHAR(128)` in core; a longer value is not a real id | all ids are 128-char hex → expected 0 |
| `C03_DUPLICATE_EXACT` | same id **and** all 49 values identical to the kept row | an exact copy adds nothing | 0 duplicate ids in the API |
| `C04_DUPLICATE_ID_CONFLICT` | same id, different values | keep the **best version**: valid date → most filled fields → latest `date_police_notified`. The others are rejected | 0 expected; the rule protects against amended reports or a double load |
| `C05_INVALID_CRASH_DATE` | `crash_date` missing, not a date, or impossible (e.g. 02/30/2020) | every question needs the crash time; `crash_date` is `NOT NULL` | date range 2013-03-03 → 2026-11-20 |
| `C06_FUTURE_CRASH_DATE` | `crash_date` later than the run time | impossible | max date = yesterday → expected 0 |

Rows **before Sept 2017** (99,242 = 8.9 %) are **kept**. They are valid crashes. The views filter the 2018–2025 window instead of deleting history.

### 2.2 Value rules (the row is kept)

| Rule | Condition → action | Why | Expected on real data |
|---|---|---|---|
| `V01_WHITESPACE` | leading, trailing or double spaces trimmed; spaces-only → NULL | one spelling per label; spaces are not information | small |
| `V02_LABEL_CASE` | category label → UPPER case | the source labels are upper case; prevents "Clear" vs "CLEAR" duplicates in dimensions | small |
| `V03_FLAG_INVALID` | Y/N flag with another value → NULL | only Y and N have a meaning | `hit_and_run_i` holds only Y, N or empty |
| `V04_NUMBER_FORMAT` | `4.0` → 4, `1,234` → 1234 | the API shows `num_units` stored as `4.0`, `5.0`, `6.0` | up to **15,318** if the CSV export keeps this format |
| `V05_NOT_A_NUMBER` | non-numeric text, or a value too big for SMALLINT/INTEGER → NULL | cannot be cast | 0 expected |
| `V06_NEGATIVE_VALUE` | negative count, speed, lane count or street number → NULL | impossible | injuries min = 0 → 0 expected |
| `V07_SPEED_ZERO` | `posted_speed_limit = 0` → NULL | no road is signed 0 mph: 0 means "not recorded" | **7,949** |
| `V08_SPEED_INVALID` | speed not a multiple of 5 between 5 and 70 → NULL | MUTCD §2B.13: limits are posted in 5 mph steps; Illinois maximum 70 mph; `99` is a placeholder | **826** (incl. 66 × `99`) |
| `V09_LANES_IMPLAUSIBLE` | `lane_cnt > 12` → NULL | values up to 1,191,625 exist; >12 lanes do not exist on Chicago streets | **190** |
| `V10_UNITS_ZERO` | `num_units = 0` → NULL | a crash has at least one unit | 0 (min = 1) |
| `V11_COORDINATES_INVALID` | lat/long = 0, outside the Chicago box, or only one of them → both NULL | 0,0 is a placeholder | **75** (all out-of-box rows are zeros) |
| `V12_TIME_PARTS_DERIVED` | `crash_hour`, `crash_day_of_week`, `crash_month` **recomputed from `crash_date`** when missing or different | one source of truth; the parts can never disagree | hour mismatches = 0 in the API |
| `V13_POLICE_BEFORE_CRASH` | `date_police_notified < crash_date` → NULL | impossible order of events | **1** |
| `V14_POLICE_DATE_INVALID` | notification date not a real date → NULL | cannot be cast | 0 expected |
| `V15_DIRECTION_INVALID` | street direction not N/S/E/W → NULL | closed set | 0 expected |
| `V16_DAMAGE_UNKNOWN` | damage not one of the 3 bands → NULL | `damage_category` is a closed dimension (FK) | 0 expected (3 labels, 100 % filled) |
| `V17_INJURY_TOTAL_DERIVED` | `injuries_total` missing but all 4 parts present → sum of parts | fills a value from related fields of the same crash | small |

**Missing values policy (not blind dropping):**
- Required fields (id, crash_date) → reject.
- Derived time parts → always computed.
- Category labels → NULL foreign key, and the row is kept (views use LEFT JOIN).
- Y/N flags → NULL means **"not recorded"**, never "No". For example, `hit_and_run_i` is empty in 68 % of rows.
- Disguised missing labels (`UNKNOWN`, `UNABLE TO DETERMINE`, `NOT APPLICABLE`) are **kept as labels and flagged**. `contributory_cause.is_undetermined` is set for them, and Q2/Q3 exclude them explicitly.

**Type conversions:**

| From | To |
|---|---|
| `MM/DD/YYYY HH:MI:SS AM` | `TIMESTAMP` |
| Y/N | `BOOLEAN` |
| counts | `SMALLINT` / `INTEGER` |
| coordinates | `NUMERIC(9,6)` (rounded to 6 decimals, about 0.1 m) |
| labels | `VARCHAR` + dimension foreign keys |

`LOCATION` is not loaded, because it repeats latitude and longitude.

---

## 3. Layer 2 – Gate 1: pre-load validation (`scripts/validation.py`)

These checks run on `data/clean/crashes_clean_<run>.csv` and `crashes_rejected_<run>.csv` **before any row is inserted**.

| Check | Rule | Failure condition |
|---|---|---|
| P01 | clean file exists and is not empty | file missing or 0 bytes |
| P02 | header = the 48 expected columns, same names, same order | a missing, extra or renamed column = **schema change** |
| P03 | every record has 48 fields | truncated or corrupt file |
| P04 | required fields present: `crash_record_id`, `crash_date`, `crash_hour`, `crash_day_of_week`, `crash_month` | any empty |
| P05 | every value converts to its PostgreSQL type and fits its column length | e.g. `crash_hour = "abc"`, label longer than `VARCHAR(100)` |
| P06 | values inside their domain: ranges, damage label in the dimension, N/S/E/W, police ≥ crash | e.g. `injuries_total = -3`, `damage = "UNKNOWN DAMAGE"` (= invalid FK) |
| P07 | `crash_record_id` unique (the file is sorted by id, so a duplicate sits next to its copy) | duplicate or unsorted id |
| P08 | raw rows = clean + rejected; file counts = cleaning counts; clean > 0 | any difference |
| P09 | rejected ≤ `MAX_REJECT_RATIO` (default **1 %**) of raw rows | more rejected |
| P10 | rejected file valid: known rule id, raw values stored as JSON | unknown rule or bad JSON |

**Why 1 % for P09:** in the source, the id and `crash_date` are complete and there are no duplicate ids, so the normal reject rate is close to 0. If more than 1 % is rejected, something structural is wrong: the export date format changed, or the cleaning has a bug. Loading would then silently lose crashes. The value is configurable (`MAX_REJECT_RATIO` in `.env`).

**Failure behaviour:**
- All failed checks are logged at ERROR level with up to 5 examples each.
- The run is stored as `FAILED` with `failed_step = pre_load_validation`.
- The process exits with **code 2**.
- `core` is not touched.

---

## 4. Layer 3 – Gate 2: post-load SQL checks (`sql/quality_checks.sql`)

One SQL query returns one row per check: `check_id, category, check_name, severity, measured, threshold, unit, status`. Here `status = PASS if measured <= threshold`. The Python runner logs the summary, stores it in `staging.quality_check_results`, and **raises `QualityCheckError` if any MANDATORY check fails**.

The SQL uses table names without a schema. The runner sets `search_path`: `core, staging` for the real data, `qa_test` for the bad-data test. The **same rules** therefore check both.

### A. Primary key uniqueness
| Id | Rule | Severity | Threshold |
|---|---|---|---|
| PK01 | `crashes.crash_record_id` has no duplicates (`count(*) - count(DISTINCT id)`) | MANDATORY | 0 rows |
| PK02 | `crash_record_id` never NULL or empty | MANDATORY | 0 |
| PK03 | no duplicate id or label in any of the 6 dimension tables | MANDATORY | 0 |

```sql
SELECT 'PK01', ..., (SELECT count(*) - count(DISTINCT crash_record_id) FROM crashes)::numeric, 0, 'rows'
```

### B. Foreign key integrity
| Id | Rule | Severity | Threshold |
|---|---|---|---|
| FK01–FK07 | every non-NULL FK of the fact (weather, lighting, surface, first crash type, primary cause, secondary cause, damage) exists in its dimension | MANDATORY | 0 orphan rows |
| FK08 | no dimension table is empty | MANDATORY | 0 |
| FK09 | (load-time) every category **label** in the clean data found its dimension row, so there are no silent NULL keys | MANDATORY | 0 |

```sql
SELECT count(*) FROM crashes c LEFT JOIN weather_condition d ON d.weather_condition_id = c.weather_condition_id
WHERE c.weather_condition_id IS NOT NULL AND d.weather_condition_id IS NULL      -- orphan = no parent row
```

### C. Null thresholds (completeness)
| Id | Column | Severity | Max NULL | Justification |
|---|---|---|---|---|
| NL01 | `crash_date` | MANDATORY | 0 % | required by all 3 questions; rows without it are rejected earlier |
| NL02 | hour / day of week / month | MANDATORY | 0 % | always derived from `crash_date` (Q1) |
| NL03 | `injuries_total` | MANDATORY | 1 % | source 0.21 % NULL; used by Q1–Q3 |
| NL04 | primary cause FK | MANDATORY | 1 % | source 0 % NULL (Q2) |
| NL05 | weather FK | MANDATORY | 1 % | source 0 % NULL (Q3) |
| NL06 | lighting FK | MANDATORY | 1 % | source 0 % NULL (Q3) |
| NL07 | damage FK | MANDATORY | 1 % | source 0 % NULL (Q3 "> $1,500" share) |
| NL08 | latitude / longitude | WARNING | 2 % | source 0.78 % NULL + 75 placeholders = 0.79 %; maps only, not the 3 questions |

**Why 1 %:**
- The measured rate in the source is 0–0.21 %.
- 1 % leaves room for normal daily variation, which is at least four times the measured rate.
- A real problem raises it far above 1 %. Examples: a broken label mapping, a renamed column, or new labels that the cleaning nulls.
- One percent of 1.1 M rows is about 11,000 crashes, which is enough to bias the per-category rates in Q2 and Q3.

### D. Numerical validation
| Id | Rule | Severity | Threshold |
|---|---|---|---|
| NR01 | no negative injuries, units, lanes, speed, street number | MANDATORY | 0 |
| NR02 | hour 0–23, day 1–7, month 1–12 | MANDATORY | 0 |
| NR03 | speed limit = multiple of 5 in 5–70 (MUTCD, Illinois max) | MANDATORY | 0 |
| NR04 | `lane_cnt` 0–12 | MANDATORY | 0 |
| NR05 | `num_units` ≥ 1 | MANDATORY | 0 |
| NR06 | coordinates inside the Chicago box (lat 41.6–42.1, lon −88.0 to −87.5) | MANDATORY | 0 |
| NR07 | `crash_date` not in the future | MANDATORY | 0 |
| NR08 | hour / day / month agree with `crash_date` | MANDATORY | 0 |
| NR09 | police notified on or after the crash | MANDATORY | 0 |
| NR10 | `injuries_total` = sum of its 4 parts | **WARNING** | 0 (any count is reported) |

NR10 is a warning because the source sometimes disagrees, and we cannot know which number is correct. The values are kept as published and reported. The Phase 1 views define an injury crash by `injuries_total > 0`.

### E. Raw vs clean reconciliation (traceability)
| Id | Rule | Severity | Threshold |
|---|---|---|---|
| RC01 | raw rows in `staging.crashes_raw` = clean + rejected of the latest run | MANDATORY | 0 difference |
| RC02 | rows in `crashes` = clean rows of the run | MANDATORY | 0 |
| RC03 | rejected count of the run = rows in `crashes_rejected` for that run | MANDATORY | 0 |
| RC04 | every raw `crash_record_id` is in `crashes` **or** in `crashes_rejected` | MANDATORY | 0 untraceable ids |
| RC05 | rejected ≤ 1 % of raw | MANDATORY | 1 % (same reason as P09) |
| RC06 | the fact table was built from the raw snapshot now in staging (`_source_file`, `_loaded_at`) | MANDATORY | 0 mismatch |
| IN01–IN03 | raw, clean and rejected counts | INFO | – |

RC06 makes a manual `quality` run fail when a new raw snapshot was ingested but not yet transformed. The core is then out of date, and the failure says so.

### F. Categorical consistency
| Id | Rule | Severity | Threshold |
|---|---|---|---|
| CV01 | `is_undetermined` is TRUE exactly for UNABLE TO DETERMINE / NOT APPLICABLE (Q2 depends on it) | MANDATORY | 0 |
| CV02 | dimension labels trimmed and upper case | MANDATORY | 0 |
| CV03 | `damage_category` has exactly the 3 official bands | MANDATORY | 0 |
| CV04 | weather labels outside the 12 verified in Phase 1 | WARNING | 0 (a new label is accepted but must be reviewed) |

### Where the Phase 1 checks went

Phase 1 had 13 descriptive checks (`B01`–`B13`, all INFO or WARN, nothing stopped). The Phase 1 proposal refers to some of them. Phase 3 replaced the file with the gate above:

| Phase 1 | Meaning | Phase 3 |
|---|---|---|
| B01 | core row count | IN02 (+ RC02 reconciliation) |
| B02 | crashes before full coverage (< 2017-09-01) | not an error: kept in `core`, excluded by `in_analysis_window` in the views (analysis scope) |
| B03 | `crash_date` in the future | rule C06 + NR07 |
| B04 | police notified before crash | rule V13 + NR09 + `chk_police_after_crash` |
| B05 | hour / day / month do not match `crash_date` | rule V12 + NR08 |
| B06 | injury breakdown does not add up | NR10 (WARNING, values kept) |
| B07 | missing injury counts | NL03 |
| B08 | missing coordinates | NL08 (WARNING) |
| B09 | coordinates outside Chicago | rule V11 + NR06 + `chk_chicago_latitude/longitude` |
| B10 | unusual posted speed limit | rules V07 / V08 + NR03 + `chk_speed_limit_valid` |
| B11 | unusual lane count | rule V09 + NR04 + `chk_lane_cnt_range` |
| B12 | undetermined primary cause | CV01 (`is_undetermined` flag; excluded in Q2) |
| B13 | unknown weather or lighting | CV04 for new labels; `UNKNOWN` is excluded in the Q3 view |

---

## 5. Layer 4 – Database constraints

| Table | Constraint | Defined in |
|---|---|---|
| `core.crashes` | PK `crash_record_id`; 7 FK to the dimensions; `crash_date NOT NULL`; CHECK hour/day/month ranges, speed ≥ 0, units ≥ 0, injuries ≥ 0, lat/long ranges | `schema.sql` (Phase 1) |
| `core.crashes` | `NOT NULL` on `crash_hour`, `crash_day_of_week`, `crash_month` | `phase3_schema.sql` |
| `core.crashes` | CHECK `chk_speed_limit_valid` (5–70, step 5), `chk_lane_cnt_range` (0–12), `chk_num_units_min` (≥ 1), `chk_police_after_crash`, `chk_chicago_latitude`, `chk_chicago_longitude`, `chk_street_direction` | `phase3_schema.sql` |
| 6 dimensions | PK surrogate id, UNIQUE label; CHECK label = `upper(btrim(label))` (5 open dimensions); damage `min/max` CHECK + UNIQUE `sort_order` | `schema.sql` + `phase3_schema.sql` |
| `staging.cleaning_runs` | PK `run_id`; CHECK status; CHECK `raw_rows = clean_rows + rejected_rows` | `phase3_schema.sql` |
| `staging.crashes_rejected` | PK `(run_id, raw_row_number)`; FK `run_id` → `cleaning_runs` | `phase3_schema.sql` |
| `staging.quality_check_results` | PK `(run_id, check_id)`; CHECK severity and status | `phase3_schema.sql` |

Constraints and SQL checks overlap on purpose. Constraints stop bad rows at insert time. The checks also cover what constraints cannot express: thresholds, reconciliation, and consistency between columns. They also still work if a constraint is missing or bypassed, for example when FK triggers are disabled with `session_replication_role = replica` during a bulk load. Scenario B proves both.

---

## 6. Logging and pipeline halt behaviour

| Event | Log | Stored | Exit code | Data |
|---|---|---|---|---|
| all checks PASS | `[PASS]` lines, `Result: ... 0 FAIL (mandatory)`, `COMMIT` | `staging.cleaning_runs` SUCCESS, `quality_check_results`, `docs/quality_report.md` | **0** | new snapshot visible |
| WARNING rule trips | `[WARN] ... (WARNING)` | same, status FAIL / severity WARNING | 0 | loaded |
| Gate 1 FAIL | `[FAIL] Pnn ...` (ERROR) + `PIPELINE HALTED at pre-load validation` | run FAILED, `failed_step = pre_load_validation`, `docs/cleaning_report_failed.md` | **2** | `core` untouched |
| Gate 2 FAIL | `[FAIL] XXnn ... (MANDATORY)` (ERROR) + one `FAILED RULE XXnn - <rule>` line per failed rule + `PIPELINE HALTED` + `The load was ROLLED BACK` | run FAILED, `failed_step = quality_checks`, results stored **after** the rollback, `docs/quality_report_failed.md`, `docs/cleaning_report_failed.md` | **3** | previous snapshot kept; views never see the bad data |
| constraint violation / other error | `FAILED: <error>` | run FAILED | 1 | rolled back |

After a failure the pipeline **never reports success**, and it never overwrites the last good `cleaning_report.md` / `quality_report.md`. The final `PHASE 3 SUMMARY` block shows `Status : FAILED`, the exit code, the failed step and the error. The downstream step (analytical views) is not reached.

---

## 7. PASS / FAIL examples (excerpts from real runs, shortened)

The full logs are in [`docs/test_logs/`](docs/test_logs/README.md). They were produced in the development sandbox on PostgreSQL 16 with **synthetic data that has known planted problems**; see that README.

**Scenario A – clean data (1,115,182 raw rows) → PASS, exit 0**
```
[PASS] P01 ... [PASS] P10                                       (pre-load validation 10/10)
[PASS] PK01 crashes.crash_record_id has no duplicates          measured=0 allowed<=0 rows (MANDATORY)
[PASS] FK01 every weather_condition_id exists in weather_condition  measured=0 allowed<=0 orphan rows (MANDATORY)
[PASS] RC01 raw rows = clean rows + rejected rows (latest run) measured=0 allowed<=0 rows difference (MANDATORY)
[WARN] CV04 weather labels outside the 12 verified in Phase 1   measured=1 allowed<=0 labels (WARNING)   (planted)
[WARN] NR10 injuries_total equals the sum of its 4 parts        measured=2 allowed<=0 rows (WARNING)     (planted)
Result: 40 checks, 38 PASS, 0 FAIL (mandatory), 2 WARNING
COMMIT: core.crashes now holds 1,115,173 clean rows
```

**Scenario B – intentional bad data → FAIL, halt, exit 3** (`docker compose run --rm transform bad-data-test`)
```
B1 [FAIL] P04 required fields are present  <- line 42: crash_date is empty
B1 [FAIL] P06 values are inside their allowed domain  <- injuries_total='-3', damage='UNKNOWN DAMAGE' (invalid FK)
B1 [FAIL] P07 crash_record_id is unique  <- line 13: duplicate crash_record_id
B2 baseline: Result: 39 checks, 38 PASS, 0 FAIL (mandatory), 1 WARNING   (control: the copy passes; the warning is a planted new weather label, CV04)
B2 [FAIL] PK01 crashes.crash_record_id has no duplicates       measured=1 allowed<=0 (MANDATORY)
B2 [FAIL] NR01 no negative counts                              measured=1 allowed<=0 (MANDATORY)
B2 [FAIL] FK01 every weather_condition_id exists               measured=1 allowed<=0 orphan rows (MANDATORY)
B2 [FAIL] RC02 rows in crashes = clean rows of the latest run  measured=1 allowed<=0 (MANDATORY)
B2 Result: 39 checks, 33 PASS, 4 FAIL (mandatory), 2 WARNING
B3 duplicate primary key   -> rejected by PostgreSQL: 23505 duplicate key value violates unique constraint
B3 negative injuries_total -> rejected by PostgreSQL: 23514 violates check constraint "chk_injuries_non_negative"
B3 orphan foreign key      -> rejected by PostgreSQL: 23503 violates foreign key constraint
Cleanup: schema qa_test dropped - database back to its valid state
Production check: core.crashes and staging.crashes_raw UNCHANGED
FAILED RULE FK01 - every weather_condition_id exists in weather_condition
FAILED RULE NR01 - no negative counts (injuries, units, lanes, speed, street no.)
FAILED RULE PK01 - crashes.crash_record_id has no duplicates
FAILED RULE RC02 - rows in crashes = clean rows of the latest run
PIPELINE HALTED: 4 mandatory quality check(s) FAILED: FK01 (...), NR01 (...), PK01 (...), RC02 (...)     -> Exit code 3
```

**Gate 2 inside the real pipeline (a new snapshot with 2 % unknown damage labels) → ROLLBACK, exit 3**
```
[FAIL] NL07 damage_category_id NULL <= 1% (Q3)   measured=1.9254 allowed<=1 % NULL (MANDATORY)
Result: 40 checks, 37 PASS, 1 FAIL (mandatory), 2 WARNING
FAILED RULE NL07 - damage_category_id NULL <= 1% (Q3)
PIPELINE HALTED: 1 mandatory quality check(s) FAILED: NL07 (...)
The load was ROLLED BACK: core keeps its previous data; the views were not refreshed.
```

**Gate 1 inside the real pipeline (2 % unreadable crash dates) → exit 2**
```
[FAIL] P09 rejected rows <= 1.0% of raw rows  <- 393 of 20,005 rows rejected (1.96%)
PIPELINE HALTED at pre-load validation ... Nothing was written to core.
```

---

## 8. How to run the checks

```powershell
docker compose run --rm transform                  # full pipeline with both gates (Scenario A)
docker compose run --rm transform quality          # post-load checks only, exit 3 on a mandatory FAIL
docker compose run --rm transform bad-data-test    # Scenario B, ends with exit 3 by design
echo $LASTEXITCODE                                 # PowerShell: show the exit code
docker compose exec postgres psql -c "SET search_path TO core, staging, public" -f /sql/quality_checks.sql
docker compose exec postgres psql -c "SELECT check_id, status, measured FROM staging.quality_check_results ORDER BY checked_at DESC, check_id LIMIT 45;"
```
