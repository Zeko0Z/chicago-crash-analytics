# Phase 3 – Data Cleaning, Relational Modeling, PostgreSQL & Data Quality: Technical Notes

**Project:** Chicago Traffic Crash Analytics · **Dataset:** City of Chicago *Traffic Crashes – Crashes* (`85ca-t3if`) · **Builds on:** Phase 1 (schema, views) and Phase 2 (raw ingestion)

## 1. Phase 3 overview

Phase 3 turns the untouched raw layer (`staging.crashes_raw`, 49 TEXT columns) into a clean, typed **star schema** in `core`. One command runs it, and a failed check halts it:

```
docker compose run --rm transform
 1 read raw (read-only) -> 2 Python cleaning -> 3 GATE 1 pre-load validation -> 4 load star schema
 -> 5 GATE 2 post-load SQL quality checks (before COMMIT) -> 6 analytical views (only after a PASS)
```

**What was added:**

| Area | Files |
|---|---|
| Python | `cleaning.py`, `validation.py`, `load_core.py`, `quality_checks.py`, `transformation.py`, `bad_data_test.py` |
| SQL | `phase3_schema.sql`, `transformations.sql`, `quality_checks.sql` (rewritten), `analytical_queries.sql`, `relationships.sql` |
| Docker | a `transform` service |
| Documentation | the ER diagram, `DATA_QUALITY.md`, and 85 unit tests |

**What stays unchanged:**
- The raw table: the pipeline only reads it, and the tests verify this with an md5 over every row.
- The three analytical questions and their Phase 1 views.
- The Phase 1/2 services, volumes and network.

## 2. Cleaning methodology

- **Where:** Python (`scripts/cleaning.py`, pure functions, unit-tested). Rows are read from PostgreSQL with a server-side cursor, 5,000 at a time, ordered by `btrim(crash_record_id)`. Memory stays flat: 43 MB for 1.1 M rows.
- **Reject only what cannot be used:** no id or no valid `crash_date`. Every other problem is fixed at **value level**, so the crash stays.
- **Domain-aware:** every rule is tied to evidence from the real dataset (API aggregates, 21 Nov 2026) or to a published standard. See [`DATA_QUALITY.md`](../DATA_QUALITY.md) §2.
- **Traceable:** every change is counted per rule and per column. Every rejected row is stored with its rule id, reason and original values in `staging.crashes_rejected`.
- **Deterministic:** the same snapshot always gives the same output, and duplicates are resolved by a fixed ranking.

## 3. Cleaning decisions

| Problem (requirement) | Decision | Rule ids |
|---|---|---|
| Missing values | Required fields (id, `crash_date`) → reject. Time parts → derived from `crash_date`. Labels → NULL FK, row kept. Y/N flags → NULL = "not recorded" (never "No"). Disguised missing labels (`UNKNOWN`, `UNABLE TO DETERMINE`, `NOT APPLICABLE`) → kept and flagged (`is_undetermined`), excluded in Q2/Q3. `injuries_total` rebuilt from its 4 parts when only the total is missing. | C01, C05, V12, V17 |
| Duplicate records | Exact copies → keep one | C03 |
| Duplicate `CRASH_RECORD_ID` | Keep the best version (valid date → most filled fields → latest police notification); reject the others | C04 |
| Invalid values | speed 0 → NULL (7,949 in source); speed not 5–70 in 5-mph steps → NULL (826, incl. 66 × `99`); lanes > 12 → NULL (190, max 1,191,625); coordinates 0 / outside Chicago → NULL (75); units 0; bad street direction; unknown damage band; police notified before crash (1) | V07–V11, V13, V15, V16 |
| Incorrect data types | `4.0` / `1,234` → whole numbers (`num_units` really contains `4.0`); non-numeric text or overflow → NULL; values cast to TIMESTAMP, BOOLEAN, SMALLINT, INTEGER, NUMERIC(9,6) | V04, V05 |
| Invalid dates | impossible / unreadable / future `crash_date` → reject; bad police date → NULL | C05, C06, V14 |
| Invalid numerical values | negative counts → NULL | V06 |
| Inconsistent categories | trim + collapse spaces + UPPER case; Y/N values validated; derived time parts recomputed | V01, V02, V03, V12 |

Pre-2017 crashes (8.9 %) are **kept**, because they are valid history. The views select the 2018–2025 window.

## 4. Before / after row counts

### 4a. Verified on the loaded data (written automatically by `transform`)

<!-- CLEANING-SUMMARY:START -->
_Verified on the loaded data by run `20261201T125915Z-91ab3e` (raw snapshot `crashes_20261201T115234Z-4ef34b.csv`). Full report: [`cleaning_report.md`](cleaning_report.md)._

| Raw rows | Clean rows loaded | Rejected rows | of which duplicates |
|---:|---:|---:|---:|
| 1,117,933 | 1,117,933 | 0 | 0 |

- Rejected by rule: none.
- Values fixed by rule: V07_SPEED_ZERO 7,953, V08_SPEED_INVALID 830, V09_LANES_IMPLAUSIBLE 190, V11_COORDINATES_INVALID 75, V01_WHITESPACE 1, V13_POLICE_BEFORE_CRASH 1.
<!-- CLEANING-SUMMARY:END -->

### 4b. Expected from the source (API aggregates, 21 Nov 2026)

These are counts of the conditions in the published data, not results of our run.
- **Rows:** 1,115,182, with 0 duplicate ids, so the expected rejected rows are close to 0.
- **Values the rules should change:**

| Rule | Expected changes |
|---|---:|
| V07 speed 0 | 7,949 |
| V08 invalid speed | 826 |
| V09 lane count above 12 | 190 |
| V11 coordinate placeholders | 75 |
| V13 police notified before crash | 1 |
| V04 `num_units` written as `4.0` / `5.0` / `6.0` | up to 15,318, if the CSV export keeps that format |

### 4c. Sandbox test runs (synthetic data with planted problems – proves the rules, not real statistics)

| Data | Raw rows | Clean rows | Rejected (duplicates) | Time | Peak RAM |
|---|---:|---:|---:|---:|---:|
| test set | 20,005 | 19,996 | 9 (5) | 3 s | – |
| full size | 1,115,182 | 1,115,173 | 9 (5) | 2 min 47 s | 43 MB |

All 9 planted rejects were caught by the expected rule: C03 × 3, C04 × 2, C05 × 3, C06 × 1.

## 5. Data type conversions

| Raw (TEXT) | Core type | Note |
|---|---|---|
| `crash_date`, `date_police_notified` `MM/DD/YYYY HH:MI:SS AM` | `TIMESTAMP` | local Chicago time, as published |
| 9 Y/N flags | `BOOLEAN` | empty = NULL (not recorded) |
| hour, day of week, month, speed, units, injuries ×7, beat | `SMALLINT` | hour/day/month derived from `crash_date` |
| `lane_cnt`, `street_no` | `INTEGER` | |
| latitude, longitude | `NUMERIC(9,6)` | rounded to 6 decimals (≈ 0.1 m) |
| weather, lighting, surface, first crash type, causes ×2, damage | dimension `SMALLINT` FK | label → surrogate key by JOIN in SQL |
| other labels / text | `VARCHAR(n)` | trimmed, upper case |
| `crash_year` | generated column | `EXTRACT(YEAR FROM crash_date)` |
| `location` | not loaded | duplicates latitude/longitude |

## 6. Relational database design

![ER diagram](er_diagram.png)

(Source: [`er_diagram.dot`](er_diagram.dot); vector version: [`er_diagram.svg`](er_diagram.svg).)

**Star schema:**
- **Fact `core.crashes`:** one row per crash (grain = `crash_record_id`). It holds the measures (injury counts, `num_units`) and the time attributes.
- **Six dimension tables:** weather, lighting, road surface, first crash type, contributory cause and damage category.
- **Role-playing dimension:** `contributory_cause` is used twice, for the primary and the secondary cause.
- **Audit tables in `staging`:** `cleaning_runs`, `crashes_rejected` and `quality_check_results`.

**Why this design:**
1. It is the Phase 1 model. It was already designed around the three questions, so it is filled and hardened, not rebuilt.
2. Every attribute that a question groups by is a dimension: Q2 cause, Q3 weather, lighting and damage. The fact stays narrow and the labels are stored once.
3. The time parts that Q1 needs (`crash_hour`, `crash_day_of_week`, `crash_year`) are columns of the fact. A date dimension and a location dimension were **considered and rejected**: no question needs calendar or geography hierarchies, and the brief says "no unnecessary tables".
4. Low-value descriptive labels (e.g. `trafficway_type`) stay as `VARCHAR` attributes on the fact, which are degenerate dimensions.

**Reproducible loading:** `sql/transformations.sql` runs in one transaction.
1. COPY the clean file into a temp table.
2. `INSERT ... ON CONFLICT DO NOTHING` for the dimensions. Surrogate ids stay stable between runs; the test confirmed identical ids after a re-run.
3. `TRUNCATE` and reload the fact (full refresh).

Re-running gives the same result and never duplicates.

**Change from the Phase 1 proposal:** the proposal planned an *upsert on `crash_record_id`*. Phase 3 uses a **full refresh** instead, because Phase 2 loads the raw layer as a full snapshot (each ingestion replaces `staging.crashes_raw`). Rebuilding the fact from that snapshot picks up amended reports automatically, and removes reports that the city deleted (an upsert would keep them). The `TRUNCATE` runs inside the same transaction as the load and the quality gate, so any failure rolls back to the previous fact table.

## 7. PK / FK relationships

| Table | Primary key | Foreign keys |
|---|---|---|
| `core.crashes` | `crash_record_id` (natural key from the source) | 7 FKs → 6 dimensions (`prim_` and `sec_contributory_cause_id` → `contributory_cause`) |
| 6 dimensions | surrogate `SMALLINT` id (IDENTITY; damage: fixed 1–3) + UNIQUE label | – |
| `staging.cleaning_runs` | `run_id` | – |
| `staging.crashes_rejected` | `(run_id, raw_row_number)` | `run_id` → `cleaning_runs` (1:N) |
| `staging.quality_check_results` | `(run_id, check_id)` | – (also stores manual and test runs) |

**Cardinality:** each dimension row has 0..N crashes, and each crash has 0..1 row per dimension (the FK is nullable, so the crash is kept when a label is missing). Constraints added in Phase 3 (`phase3_schema.sql`, idempotent): NOT NULL on the time parts; CHECKs for speed, lanes, units, police ≥ crash, the Chicago coordinate box and the street direction; clean-label CHECKs on the dimensions; 2 new FK indexes. `sql/relationships.sql` lists every PK, FK and CHECK live from the catalog.

## 8. SQL JOINs and analytical views

[`sql/analytical_queries.sql`](../sql/analytical_queries.sql) documents each query: what it calculates, the tables, why the JOIN is needed, and which question it answers.

| Query | JOIN | Answers |
|---|---|---|
| Q1a / Q1b day × hour, weekday × time band | **none**: hour and day are fact columns; single-table GROUP BY + HAVING + CASE WHEN | Q1 |
| Q2a causes per 1,000 | **INNER JOIN** fact → cause (a crash without a cause cannot be ranked) + HAVING ≥ 1,000 | Q2 |
| Q2b primary + secondary pairs | the same dimension joined **twice** (role-playing), LEFT JOIN for the secondary cause | Q2 |
| Q3a / Q3b weather, lighting, > $1,500 share | INNER JOIN to weather/lighting, **LEFT JOIN** to damage (keep crashes without a band in the totals) | Q3 |
| J1 INNER vs LEFT row counts | shows how many crashes an INNER JOIN would lose | all |
| J2 unused dimension rows | LEFT JOIN from the dimension side (anti-join) | exploration |

The **views** in `sql/views.sql` (Phase 1, unchanged) save the final answers: `v_q1_injury_rate_by_day_hour`, `v_q2_cause_severity`, `v_q3_weather_lighting_risk`. They read `v_crashes_enriched`, which LEFT JOINs the fact to all 7 dimension roles. After each successful run, the top answers are written to [`analytics_report.md`](analytics_report.md).

## 9. Data quality implementation

There are 4 layers, described in full in [`DATA_QUALITY.md`](../DATA_QUALITY.md):
1. **Cleaning rules:** 6 row rules and 17 value rules.
2. **Gate 1, pre-load validation:** P01–P10. A failure exits with code 2 and leaves the database untouched.
3. **Gate 2, post-load SQL checks:** `sql/quality_checks.sql`, 40 checks covering PK uniqueness, FK integrity, null thresholds, numeric ranges, raw vs clean reconciliation and categories. A MANDATORY failure triggers a ROLLBACK and exit code 3.
4. **PostgreSQL constraints.**

Results are stored per run in `staging.quality_check_results` and `docs/quality_report.md`. The raw-vs-clean equation `raw = clean + rejected` is checked three times: in Python (P08), in SQL (RC01–RC04) and by a CHECK constraint on `cleaning_runs`.

<!-- QUALITY-SUMMARY:START -->
_Verified by the quality gate at 2026-12-01T13:05:38+00:00. Full table: [`quality_report.md`](quality_report.md)._

- **40 of 40 checks PASS**, 0 mandatory FAIL, warnings: none.
<!-- QUALITY-SUMMARY:END -->

## 10. Testing results

These were executed in the development sandbox on PostgreSQL 16.15; see [`phase3_testing_report.md`](phase3_testing_report.md) and [`test_logs/`](test_logs/README.md).

- **85 unit tests pass**, covering every cleaning rule, the validation gate, the quality runner and the SQL structure, plus the Phase 2 tests.
- **35 / 35 end-to-end checks pass:**
  - fresh-volume init;
  - Phase 2 → 3 upgrade;
  - Scenario A pass;
  - re-run idempotency;
  - raw byte-identical after the transform;
  - every SQL file through psql;
  - Scenario B;
  - Gate 1 failure (exit 2);
  - Gate 2 failure with ROLLBACK (exit 3);
  - lock contention;
  - empty raw table (clear error, exit 1).
- **Scenario A (full size, 1,115,182 rows):** exit 0. Pre-load 10/10 PASS; 38/40 post-load PASS, with 0 mandatory FAIL and 2 warnings that were planted.
- **Scenario B:**
  - duplicate PK, negative value, orphan FK and missing date are all caught (B1: P04/P06/P07; B2: PK01/NR01/FK01/RC02);
  - PostgreSQL rejects the same rows (B3);
  - `qa_test` is dropped and production is unchanged;
  - exit code 3.
- **Not executable in the sandbox:** building and running the Docker images (no Docker Hub access) and a real-data run (raw CSV not downloadable). Run these with the commands below; the reports are then generated automatically.

## 11. Docker execution instructions (Windows PowerShell)

```powershell
docker compose up -d                                   # PostgreSQL + pgAdmin (wait for "healthy")
docker compose build transform                          # builds the pipeline image (shared with ingestion)
docker compose run --rm ingestion                       # Phase 2 - only if staging.crashes_raw is empty / old
docker compose run --rm transform                       # Phase 3 - Scenario A (exit 0)
docker compose run --rm transform bad-data-test         # Scenario B (exit 3 = halted, expected)
echo $LASTEXITCODE
docker compose exec postgres psql -f /sql/relationships.sql          # PK/FK + raw vs clean counts
docker compose exec postgres psql -f /sql/analytical_queries.sql     # JOIN queries + the 3 questions
docker compose run --rm transform quality               # quality checks on the current data
```

`transform` uses the same lock as `ingestion`, so the two jobs never overlap. Then commit `docs/cleaning_report.md`, `quality_report.md`, `analytics_report.md`, `bad_data_test_report.md` and this file (now with filled blocks).
