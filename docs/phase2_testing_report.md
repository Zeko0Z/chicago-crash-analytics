# Phase 2 – Testing and Validation Report

**Date:** 21 Nov 2026  **Code version:** `scripts/__init__.py` 2.0.0

This report separates three things clearly:
- **Executed:** tests that were really run, with their result.
- **Verified on the source:** facts checked on the live Chicago Data Portal API.
- **To run on the team's machine:** steps the build environment could not run (no Docker Hub access, no direct download of the full CSV). Expected results are given so the team can confirm them before the lab.

No result below is estimated. A ✅ means the test was executed and passed.

## 1. Test environment and limitations

| Item | Situation in the build environment | Consequence |
|---|---|---|
| PostgreSQL | **PostgreSQL 16.15** server available locally | All SQL ran on a real PG 16: schema, COPY, transactions, locks, profiling |
| Docker | Docker CLI + Compose v5.7.1 available; **Docker Hub blocked** (HTTP 403 from the network proxy) | `docker compose config` validated; images could **not** be pulled or built, containers not started |
| Chicago portal | API reachable through a web-reading tool; full CSV export **not reachable** from the shell (proxy 403) | Real 1.1 M-row download not executed; source facts verified through API queries (section 6) |
| Python packages | requests 2.34, python-dotenv 1.2, pytest 9.1 installed; **psycopg not installable** (no package index) | Integration tests used a test-only stand-in that speaks the PostgreSQL wire protocol and offers the same psycopg 3 calls (`connect`, `execute`, `cursor`, `copy`, `transaction`). All project code ran unchanged; only the driver was substituted. |

## 2. Unit tests – `tests/` (in the repository) ✅ 35 passed

Run with `python -m pytest -q`. They need no database or internet. They also passed with the exact environment variables that `docker-compose.yml` gives the container.

| File | What is proven |
|---|---|
| `test_columns.py` | 49 unique columns; the Python list equals `staging.crashes_raw` in `sql/schema.sql` (same names, same order); mapping by name works with the real export order, the API alias `private_property_i` and a UTF-8 BOM; a missing, new or repeated column stops the run |
| `test_config.py` | Clear error when credentials are missing; defaults; Docker values (`postgres:5432`) win over `POSTGRES_PORT`; password never printed; invalid values rejected |
| `test_extract.py` | Saved file is byte-identical to the response (SHA-256 checked); HTTP 503 retried then succeeds; HTTP 404 not retried; HTML error page rejected; truncated CSV never becomes a landing file (no `.csv`, no `.part` left); multi-line records counted correctly; retention keeps the newest files; pre-flight reads count, metadata and update time; network error handled; header probe |
| `test_load_staging.py` | COPY statement lists the 49 columns + `_source_file`; quotes, commas, CRLF, accents and spaces-only values reach COPY unchanged, in table order; empty field sent as NULL; blank lines skipped; ragged rows rejected; partial-export guard |
| `test_profiling.py` | SQL covers every column and rule; report, JSON and notes block are written; raw sample values kept as text; empty table handled |
| `test_main.py` | Default command is `run`; `extract` end-to-end writes the landing file, the log and `runs.jsonl`; a failure gives exit code 1 and status FAILED |

Static check: `ruff` (pycodestyle, pyflakes, bugbear rules) – no findings. `python -m py_compile` – all modules compile.

## 3. End-to-end integration tests on PostgreSQL 16 ✅ 36 / 36 checks passed

**Set-up.** A real PostgreSQL 16 database was created with the project's own `sql/schema.sql`, `sql/views.sql` and `sql/ingestion_runs.sql`. A local HTTP server imitated the portal: CSV export, count API and metadata API. The test data was synthetic, in the export format, with **known planted problems**. `scripts.main` was run exactly as the container runs it.

| # | Scenario | Result |
|---|---|---|
| 1 | `staging.crashes_raw` missing | ✅ exit 1, message with the fix command |
| 2 | Database from Phase 1 (no run-log table) | ✅ `staging.ingestion_runs` created automatically |
| 3 | `check` command | ✅ source, CSV header and database reachable |
| 4 | First `run` (20,005 records) | ✅ 20,005 rows; **all 49 columns of all rows identical to the source**; quotes, commas, CRLF, non-ASCII and spaces-only values preserved; 13,309 empty fields stored as NULL; one `_source_file`, one `_loaded_at`; run logged with SHA-256; landing file byte-identical |
| 5 | Profiling accuracy | ✅ **24 / 24 planted problems found with the exact counts** (3 exact duplicate rows, 5 repeated ids, 2 with different values, 2 impossible dates, 1 bad date format, 2 non-numeric injury counts, out-of-range hour/speed/lanes/coordinates, future date, police before crash, 3 consistency errors, 6 label/format errors, 1 bad Y/N value, 2 spaces-only values); 0 false positives; missing values for all 49 columns equal an independent Python count; pre-2017 count equal |
| 6 | Re-run | ✅ same 20,005 rows (no duplicates), new `_loaded_at`, `rows_replaced` logged |
| 7 | Source returns HTTP 503 | ✅ exit 1 after retries, previous snapshot unchanged, run logged FAILED |
| 8 | PostgreSQL rejects a row in the middle of COPY (NUL byte at record 18,000) | ✅ exit 1, **ROLLBACK: previous 20,005 rows and timestamp unchanged** |
| 9 | File with 505 rows replacing 20,005 | ✅ refused (partial-export guard); accepted with `--force` |
| 10 | `load --file` with an older landing file (offline demo) | ✅ loaded; retention kept 3 files |
| 11 | Second load while one holds the lock | ✅ refused, logged FAILED |
| 12 | Run interrupted earlier (status RUNNING) | ✅ marked FAILED by the next run |
| 13 | Database unreachable | ✅ exit 1 after retries, nothing downloaded |
| 14 | `profile` command alone | ✅ report written |

**Bugs found and fixed by these tests:**
- Two runs in the same second got the same `run_id`, which violated the primary key. Fixed: the `run_id` now has a random suffix.
- With two landing files from the same second, the "newest file" was chosen by name. Fixed: chosen by modification time.

## 4. Full-scale test (same row count as the real dataset) ✅

1,115,182 synthetic records, 594 MiB CSV, through the full `run` command:

| Measure | Result |
|---|---|
| Download (local server) + validation of every record | 4.8 s |
| COPY into `staging.crashes_raw` (one transaction) | **12.5 s** |
| Profiling (25 rules, all columns) | 84 s |
| Total run | 102 s |
| **Peak RAM of the Python process** | **63 MB** (the 594 MiB file is never loaded in memory) |
| Table size in PostgreSQL | 713 MB |

On the real portal, add the download time: a few hundred MB, depending on the network.

## 5. SQL and configuration checks ✅

| Check | Result |
|---|---|
| `sql/schema.sql`, `views.sql`, `ingestion_runs.sql` on PG 16 | Applied without errors; `ingestion_runs.sql` run twice (idempotent) |
| `sql/verify_raw_load.sql` on 1,115,182 loaded rows | All 6 queries run; reconciliation difference = 0 |
| `sql/quality_checks.sql` (Phase 1, unchanged) on loaded rows | Runs; staging checks A01–A06 report real counts; C01 fails as expected until Phase 3 fills `core` |
| `docker compose config -q` | Valid with and without `--profile ingestion`. The default service list is `postgres pgadmin` (Phase 1 behaviour unchanged); with the profile it is `postgres ingestion pgadmin` |
| Missing `POSTGRES_PASSWORD` | Compose stops with "required variable POSTGRES_PASSWORD is missing a value" |
| Git ignore rules (temporary repository) | Tracked: code, SQL, docs, `.env.example`, `data/raw/.gitkeep`, `logs/.gitkeep`. Ignored: `.env`, landing CSV, `.part`, manifests, logs, `__pycache__` |

## 6. Verified on the live source (Socrata API, 21 Nov 2026)

These were checked through API queries, not through our pipeline:

- Row count **1,115,182**; metadata lists the 49 published columns, last updated 2026-11-20 16:59 UTC.
- The column order differs from the table: `CRASH_MONTH` comes after `NUM_UNITS`, and `IDOT_CONTROL_NO` comes before `LATITUDE`. This is why the loader maps by name.
- The API field for `NOT_RIGHT_OF_WAY_I` is `private_property_i`. A JSON record omits empty fields, has `location` as a GeoJSON object and dates in ISO format. These observations support the choice of CSV.
- No duplicate `crash_record_id`. Missing-value, range and consistency figures: see `docs/phase2_notes.md` §8b.

## 7. To run on the team's machine before the lab (Windows, PowerShell)

These steps need Docker Hub and the full download, which the build environment did not have. The **Expected** column comes from the tests above.

| # | Command | Expected |
|---|---|---|
| 1 | `docker compose up -d` then `docker compose ps` | `crashes_postgres` **healthy**, `crashes_pgadmin` running |
| 2 | `docker compose build ingestion` | Image `chicago-crashes-ingestion:phase2` built |
| 3 | `docker compose run --rm --entrypoint python ingestion -m pytest -q` | `35 passed` |
| 4 | `docker compose run --rm ingestion check` | Source REACHABLE, header has 49 columns, database CONNECTED, Status SUCCESS |
| 5 | `docker compose run --rm ingestion` | Download progress lines, `Extraction SUCCESS: ~1,1xx,xxx records`, `Load COMMITTED`, profiling files written, **Status SUCCESS** |
| 6 | `docker compose exec postgres psql -f /sql/verify_raw_load.sql` | raw_rows = records_fetched = rows_loaded; difference **0**; 50 TEXT columns |
| 7 | Run step 5 again (or `... ingestion load`) | Same row count; `rows_replaced` = previous count |
| 8 | Open `docs/profiling_report.md` | Real figures, close to `phase2_notes.md` §8b; the §8a block is filled automatically |
| 9 | pgAdmin → `staging.crashes_raw` → View Data | Raw text values, e.g. `crash_date` as `MM/DD/YYYY HH:MI:SS AM` |

After step 8, commit `docs/profiling_report.md`, `docs/profiling_report.json` and the updated `docs/phase2_notes.md`.
