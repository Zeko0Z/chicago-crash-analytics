# Phase 3 – Testing and Validation Report

**Date:** 21 Nov 2026  **Code version:** `scripts/__init__.py` 2.0.0

This report separates three things clearly:
- **Executed:** tests that were really run, with their result. A ✅ means the test was executed and passed.
- **Evidence:** the unedited logs of those runs are in [`test_logs/`](test_logs/README.md).
- **To run on the team's machine:** steps the build environment could not run (Docker images, real data). The expected results are given in section 9 so the team can confirm them before the lab.

No result below is estimated. All numbers come from the test runs or from the logs.

## 1. Test environment and limitations

| Item | Situation in the build environment | Consequence |
|---|---|---|
| PostgreSQL | **PostgreSQL 16.15** server available locally | All SQL ran on a real PG 16: DDL, COPY, transactions, ROLLBACK, constraints, advisory locks, views |
| Python | Python 3.13; pytest 9.1, requests 2.34, ruff 0.16 | The Docker image uses Python 3.12; the code uses no 3.13-only feature |
| psycopg | **not installable** (no package index) | The pipeline runs used a test-only stand-in that speaks the PostgreSQL wire protocol and offers the same psycopg 3 calls (`connect`, `execute`, `cursor`, server-side named cursor, `copy`, `transaction` with savepoints). All project code ran unchanged; only the driver was replaced. |
| Docker | Docker CLI + Compose v5.7.1; **no image registry access** | `docker compose config` validated; images were **not** built and containers were **not** started |
| Real data | the full CSV export is not downloadable from the build environment | The pipeline ran on **synthetic raw rows** in the exact CSV format, with **known planted problems**. Real-data counts in the docs come from aggregate API queries (21 Nov 2026), not from a run. |

**Phase 2 readiness caveat:** Phase 3 reads `staging.crashes_raw`. The real Phase 2 load (about 1.1 M rows) must be confirmed on the team's machine (section 9, step 4) before the Phase 3 numbers are taken as final.

## 2. Unit tests – `tests/` ✅ 85 passed

```
python -m pytest -q        ->  85 passed
```

| File | Tests | What it covers |
|---|---:|---|
| `test_cleaning.py` | 38 | every cleaning rule C01–C06 and V01–V17, duplicate ranking, timestamp parsing, CSV output |
| `test_validation.py` | 5 | Gate 1: a valid file passes; bad data is caught before loading; a schema change is detected; row-count reconciliation and the reject threshold; a missing file and an unknown reject rule |
| `test_data_quality.py` | 7 | Gate 2: all PASS does not raise; a MANDATORY FAIL halts but a WARNING does not; the report file; `quality_checks.sql` covers the required categories; `transformations.sql` has its steps and uses LEFT JOINs; `phase3_schema.sql` never changes the raw table; a failed run never overwrites the last good cleaning report |
| `test_columns.py`, `test_config.py`, `test_extract.py`, `test_load_staging.py`, `test_main.py`, `test_profiling.py` | 35 | Phase 2 tests (unchanged, still pass) |

The same 85 tests also pass in the container layout (only `scripts/`, `sql/`, `tests/` copied, no `docs/`, container environment variables), as in the Docker image.

**Lint:** `ruff check --select E,F,W,B --line-length 120 scripts tests` → `All checks passed!`

## 3. End-to-end integration tests on PostgreSQL 16 ✅ 35 / 35 checks passed

Each pipeline run is a separate process, like `docker compose run`. Data: 20,005 synthetic raw rows with planted problems (5 duplicate rows, 3 bad dates, 1 future date, bad speeds, lanes, coordinates, labels, flags …).

| Area | Checks | Result |
|---|---|---|
| Fresh volume | the 4 init scripts (01–04) run in order on an empty database; `phase3_schema.sql` runs a second time without error; 42 constraints in schema `core` | ✅ |
| Phase 2 → 3 upgrade | a database with only the Phase 1 + 2 objects is upgraded by `transform` itself | ✅ |
| Scenario A | exit 0; **raw table byte-identical** after the run (md5 of every row); `cleaning_runs`: raw 20,005 = clean 19,996 + rejected 9 (5 duplicates); rejected rows by rule C03 × 3, C04 × 2, C05 × 3, C06 × 1; fact has 7 FKs; all mandatory checks PASS (stored); Q1 view = 168 cells; a short but valid id is kept | ✅ |
| Re-run (idempotency) | exit 0, same row count, **same dimension surrogate ids**, two SUCCESS runs logged | ✅ |
| Manual `quality` | exit 0 | ✅ |
| SQL files | `quality_checks.sql`, `analytical_queries.sql`, `relationships.sql`, `verify_raw_load.sql` all run through `psql -v ON_ERROR_STOP=1` | ✅ |
| Scenario B (`bad-data-test`) | exit 3; schema `qa_test` removed afterwards; production `core` and raw unchanged | ✅ |
| Gate 1 failure (2 % unreadable dates in a new snapshot) | exit 2 (P09); `core` untouched; run logged `FAILED / pre_load_validation`; `cleaning_report_failed.md` written, `cleaning_report.md` still shows the last SUCCESS run | ✅ |
| Gate 2 failure (2 % unknown damage labels) | exit 3 (NL07 1.9254 % > 1 %); **ROLLBACK**: `core` keeps the previous snapshot; run logged `FAILED / quality_checks`; failed checks stored after the rollback; views not reached; a later manual `quality` fails RC06 (core older than raw) | ✅ |
| Lock | `transform` refused (exit 1) while the ingestion lock is held | ✅ |
| Empty raw table | `transform` before any raw load → exit 1, "run the Phase 2 ingestion first" | ✅ |

## 4. Full-scale test (same row count as the real dataset) ✅

1,115,182 synthetic raw rows (the API row count on 21 Nov 2026), same planted problems.

| Measure | Result |
|---|---|
| `transform` | **exit 0** in 2 min 47 s; peak memory **43 MB** |
| Steps | cleaning 1 min 17 s; Gate 1 23 s (10/10 PASS); load + Gate 2 1 min 3 s |
| Rows | raw 1,115,182 → clean 1,115,173 + rejected 9 (5 duplicates) |
| Gate 2 | 40 checks: 38 PASS, **0 mandatory FAIL**, 2 WARNING (CV04, NR10 – both planted) |
| Views | Q1 168 rows, Q2 4 rows, Q3 55 rows, monthly trend 110 rows (synthetic labels, so few causes) |
| `bad-data-test` | **exit 3** in 1.8 s; production unchanged |
| `quality` (manual) | **exit 0**; 39 checks (FK09 runs only during a load): 37 PASS, 2 WARNING |

Logs: `scenario_A_pass_full_scale_1115182_rows.log`, `scenario_B_bad_data_test_FAIL.log`, `quality_manual_PASS.log`.

## 5. Scenario A and Scenario B (brief Step 5) ✅

| Scenario | What was done | Result |
|---|---|---|
| **A – clean data** | normal `transform` | every mandatory check PASS, COMMIT, views queried, exit 0 |
| **B1** | Gate 1 on a **copy** of 200 clean rows with a duplicate id, `injuries_total = -3`, an unknown damage label (invalid FK) and an empty `crash_date` | FAIL P04, P06, P07 |
| **B2** | schema `qa_test`: 1,000 copied rows; baseline run PASS (control); then a duplicate PK, a negative value and an orphan FK planted | FAIL PK01, NR01, FK01, RC02 |
| **B3** | the same bad rows into a copy of `core.crashes` **with** its PK, CHECK and FK | PostgreSQL rejects them: 23505, 23514, 23503 |
| Restore | `qa_test` dropped; row counts and load times of `core.crashes` and `staging.crashes_raw` compared before / after | UNCHANGED |
| Halt | `FAILED RULE` line per rule, `PIPELINE HALTED`, report `docs/bad_data_test_report.md`, results stored | exit 3 |

The real raw data and the production tables are never modified by the test.

## 6. SQL and configuration checks ✅

| Check | Result |
|---|---|
| `docker compose config` (default) | services `postgres`, `pgadmin` |
| `docker compose --profile ingestion --profile transform config` | adds `ingestion`, `transform`; both use image `chicago-crashes-pipeline:latest`, `depends_on: postgres (service_healthy)`, network `crashes_net`; `transform` mounts `./data/clean`, `./logs`, `./docs` |
| Init order | `01_schema.sql`, `02_views.sql`, `03_ingestion_runs.sql`, `04_phase3_schema.sql` |
| Secrets | no password in any tracked file; credentials only from `.env` (`.env.example` has placeholders) |
| `.gitignore` (tested with `git check-ignore` in a temporary repository) | `.env`, `data/clean/*.csv`, `logs/*` ignored; `docs/test_logs/*.log` **tracked** (evidence) |
| Raw layer | no Phase 3 file writes to `staging.crashes_raw`; md5 of every raw row identical before and after (section 3) |

## 7. Problems found by the tests and fixed

| Found by | Problem | Fix |
|---|---|---|
| unit test | V01 counted an empty string → NULL as a whitespace fix | an empty value is the normal empty value, not a fix |
| unit test | the SQL structure test flagged `core.` inside comments | the test now looks only at `FROM` / `JOIN` |
| log review | Gate 1 FAIL lines were logged at INFO level | logged at ERROR |
| log review | warning rules that tripped were shown as `[FAIL]` | shown as `[WARN]` (they never halt) |
| log review | on a halt, the whole PASS/FAIL table was printed twice | one `FAILED RULE <id> - <rule>` line per failed rule |
| integration test | a failed run overwrote `docs/cleaning_report.md` | a failed run writes `cleaning_report_failed.md`; the good report stays |
| integration test | an empty raw table ended in a confusing Gate 1 message | clear error at once: "run the Phase 2 ingestion first", exit 1 |
| compose check | `docker compose build` skips services with a profile | the docs use `docker compose build transform` |

## 8. Not executed here

- Building the image and starting containers (no registry access).
- A run on the **real** Chicago data (CSV not downloadable here). The rules are verified against real-data facts from the API (`phase3_notes.md` §4b), but the real counts appear only after your run.
- psycopg itself (replaced by the protocol stand-in, section 1).

## 9. To run on the team's machine before the lab (Windows, PowerShell)

| # | Command | Expected result |
|---|---|---|
| 1 | `copy .env.example .env` and set the passwords | – |
| 2 | `docker compose up -d` then `docker compose ps` | `postgres` **healthy**, `pgadmin` running |
| 3 | `docker compose build transform` | image `chicago-crashes-pipeline:latest` built |
| 4 | `docker compose run --rm ingestion` (skip if Phase 2 data is already loaded) | exit 0; `SELECT count(*) FROM staging.crashes_raw` ≈ the API count of that day (1,115,182 on 21 Nov 2026) |
| 5 | `docker compose run --rm transform` then `echo $LASTEXITCODE` | **0**; raw = clean + rejected; rejected close to 0 (the API showed 0 duplicate ids); 0 mandatory FAIL; `[WARN]` lines possible (they do not stop the run) |
| 6 | `docker compose run --rm transform quality` | exit 0 |
| 7 | `docker compose run --rm transform bad-data-test` then `echo $LASTEXITCODE` | **3**; `FAILED RULE` FK01, NR01, PK01, RC02; `Production check: ... UNCHANGED` |
| 8 | `docker compose exec postgres psql -f /sql/relationships.sql` | 11 primary keys, 8 foreign keys, the CHECK constraints |
| 9 | `docker compose exec postgres psql -f /sql/analytical_queries.sql` | every query returns rows (real labels, so more causes than in the sandbox) |
| 10 | `docker compose run --rm --entrypoint python ingestion -m pytest -q` | 85 passed |
| 11 | pgAdmin → `core` → `crashes` → Constraints | PK, 7 FKs, CHECKs visible |
| 12 | save the logs (see [`test_logs/README.md`](test_logs/README.md)) and commit `docs/cleaning_report.md`, `quality_report.md`, `analytics_report.md`, `bad_data_test_report.md`, `phase3_notes.md` | the real numbers are now in the repository |

If step 5 stops with exit 2 or 3, read the `[FAIL]` / `FAILED RULE` lines: the pipeline did what it was built to do, and `core` still holds the previous data.
