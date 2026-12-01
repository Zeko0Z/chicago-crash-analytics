# Chicago Traffic Crash Analytics – Data Engineering Project

> **Status: Phase 4 (workflow orchestration with Kestra).**
> - **Phase 1** built the PostgreSQL schema and a Docker environment with PostgreSQL and pgAdmin.
> - **Phase 2** added a containerised **Python ingestion pipeline**. It stores an untouched copy of the official dataset in the raw layer (`staging.crashes_raw`).
> - **Phase 3** adds a **Python cleaning and validation pipeline** that loads a clean **star schema** in `core`. Automated **data quality gates** halt the pipeline on bad data, and SQL JOIN queries and views answer the three questions.
> - **Phase 4** adds **Kestra** to the same Docker Compose project. The flow [`flows/main_pipeline.yaml`](flows/main_pipeline.yaml) runs **Ingestion → Cleaning → PostgreSQL Loading → SQL Quality Checks** in strict order, daily at 03:00 (Cairo) or on demand, and re-runs never duplicate rows. See [section 18](#18-phase-4--orchestration-with-kestra).
>
> Rules and thresholds: [`DATA_QUALITY.md`](DATA_QUALITY.md).

---

## 1. Project overview

Chicago records about one traffic crash every few minutes. This project builds an end-to-end data pipeline that collects the City of Chicago's public crash data, stores it in a well-designed PostgreSQL database, and answers three questions about **when**, **why** and **in which conditions** crashes cause injuries.

- Proposal (Phase 1): [`docs/proposal.pdf`](docs/proposal.pdf) (source: [`docs/proposal.md`](docs/proposal.md))
- Phase 2 technical notes: [`docs/phase2_notes.md`](docs/phase2_notes.md)
- Phase 2 defense guide: [`docs/phase2_defense_guide.md`](docs/phase2_defense_guide.md)
- Phase 2 testing report: [`docs/phase2_testing_report.md`](docs/phase2_testing_report.md)
- **Phase 3 technical notes:** [`docs/phase3_notes.md`](docs/phase3_notes.md) · **data quality rules:** [`DATA_QUALITY.md`](DATA_QUALITY.md) · **ER diagram:** [`docs/er_diagram.png`](docs/er_diagram.png)
- Phase 3 defense guide (Egyptian Arabic + English): [`docs/phase3_defense_guide.md`](docs/phase3_defense_guide.md) · testing report: [`docs/phase3_testing_report.md`](docs/phase3_testing_report.md) · test logs: [`docs/test_logs/`](docs/test_logs/README.md)
- **Phase 4 notes (Kestra):** [`docs/phase4_notes.md`](docs/phase4_notes.md) · lab demo script + questions: [`docs/phase4_defense_guide.md`](docs/phase4_defense_guide.md) · test logs: [`docs/test_logs/phase4/`](docs/test_logs/phase4/README.md)

## 2. Dataset

| Item | Value |
|---|---|
| Name | **Traffic Crashes – Crashes** |
| Publisher | City of Chicago Data Portal (data from Chicago Police Department E-Crash reports) |
| Landing page | https://data.cityofchicago.org/d/85ca-t3if |
| CSV download (used by the pipeline) | https://data.cityofchicago.org/api/views/85ca-t3if/rows.csv?accessType=DOWNLOAD |
| JSON API (SODA) | https://data.cityofchicago.org/resource/85ca-t3if.json |
| Rows | **1,115,182** (API, 21 Nov 2026; 1,112,485 on 12 Nov 2026; grows every day) |
| Columns | **49** published columns |
| Date range | 2013-03-03 → 2026-11-20 (citywide coverage only from **September 2017**) |
| Primary key | `CRASH_RECORD_ID` |
| Update frequency | Daily |

Check the current row count yourself (open in a browser):
`https://data.cityofchicago.org/resource/85ca-t3if.json?$select=count(*)`

Column-by-column details are in [`docs/data_dictionary.md`](docs/data_dictionary.md).

## 3. Analytical questions

1. **When are crashes most dangerous?** For 2018–2025, which day-of-week and hour-of-day combinations have the highest percentage of crashes with at least one injury?
2. **Which causes are the most dangerous?** Among primary contributory causes with at least 1,000 crashes (2018–2025, undetermined causes excluded), which have the most severe crashes (fatal or incapacitating injury) per 1,000 crashes?
3. **Do weather and light matter?** How much do weather and lighting conditions raise or lower the injury-crash rate compared with the average, and what share of those crashes cause more than $1,500 of damage?

Each question has a ready SQL view in [`sql/views.sql`](sql/views.sql).

## 4. Architecture

![Architecture diagram](docs/architecture.png)

| # | Component | Responsibility | Phase |
|---|---|---|---|
| 1 | Public Dataset / API | Chicago Data Portal publishes crash data as CSV and JSON (Socrata API). | Source |
| 2 | Python Ingestion | Downloads the CSV export, keeps an untouched copy in `data/raw`, bulk-loads it into `staging`, profiles it. | **2 – built** |
| 3 | Python Transform | Cleans the raw rows, validates them before loading, loads the star schema in `core`, runs the quality gate, refreshes the analytical answers. | **3 – built** |
| 4 | PostgreSQL | Stores raw (`staging`), clean (`core`: 1 fact + 6 dimensions) and reporting (`analytics` views) data. | **1 – built, 3 – hardened** |
| 5 | Kestra | Runs ingestion → cleaning → loading → quality checks in order, daily or on demand; stops at the first failed step; logs + topology per execution. | **4 – built** |
| 6 | Dashboard | Shows the three questions as charts using the `analytics` views. | later phase |

### Phase 2 data flow

```
Chicago Data Portal ──HTTPS──> [ingestion container: python -m scripts.main run]
   (CSV export + API)             1. check   source API + database
                                  2. extract stream CSV -> data/raw/crashes_<run_id>.csv (+ manifest, SHA-256)
                                  3. load    TRUNCATE + COPY in ONE transaction -> staging.crashes_raw
                                  4. profile read-only SQL -> docs/profiling_report.md
                                  every run -> console, logs/ingestion.log, staging.ingestion_runs
                     crashes_net (Docker network): host "postgres", port 5432
```

### Phase 3 data flow

```
staging.crashes_raw (read-only) ──> [transform container: python -m scripts.main transform]
   1. read    5,000 rows per fetch, ordered by crash_record_id (duplicates side by side)
   2. clean   23 rules -> data/clean/crashes_clean_<run>.csv + crashes_rejected_<run>.csv
   3. GATE 1  pre-load validation P01-P10            FAIL -> exit 2, database untouched
   4. load    ONE transaction: COPY -> dimensions -> core.crashes (LEFT JOINs) -> rejected rows
   5. GATE 2  sql/quality_checks.sql (40 checks)     FAIL -> ROLLBACK, exit 3
   6. COMMIT -> analytical views queried -> docs/analytics_report.md
   every run -> staging.cleaning_runs, staging.quality_check_results, docs/*_report.md
```

## 5. Technologies

| Tool | Version | Used for |
|---|---|---|
| Docker + Docker Compose | Compose **v2.24 or newer** | Running PostgreSQL, pgAdmin and the two pipeline jobs |
| PostgreSQL | 16 (`postgres:16-alpine`, official image) | Database (profiling uses PG 16 `pg_input_is_valid`) |
| pgAdmin 4 | 9.x (`dpage/pgadmin4:9`) | Web UI for the database |
| Python | 3.12 in Docker (`python:3.12-slim`); 3.11+ to run locally | Ingestion (Phase 2), cleaning + validation + quality (Phase 3) |
| requests / psycopg 3 / python-dotenv | see [`scripts/requirements.txt`](scripts/requirements.txt) | HTTP download / PostgreSQL driver + COPY / `.env` loading |
| pytest | 8+ | 100 unit tests in `tests/` |
| Kestra | open-source `kestra/kestra:v2.0.13` (pinned) + its own `postgres:16-alpine` | Orchestration, schedule, execution logs (Phase 4) |
| Dashboard tool | to be chosen in Phase 4 (e.g. Metabase or Apache Superset) | Visualization |
| Git + GitHub | – | Version control |

## 6. Repository structure

```
chicago-crash-analytics/
├── Dockerfile                   # [P2/P3] one pipeline image (python:3.12-slim) for ingestion + transform
├── docker-compose.yml           # postgres + pgadmin [P1] + ingestion [P2] + transform [P3] + kestra + kestra_postgres [P4]
├── Dockerfile.kestra            # [P4] kestra/kestra:v2.0.13 + the pipeline's Python packages
├── DATA_QUALITY.md              # [P3] every quality rule, threshold, failure behaviour, PASS/FAIL logs
├── .env.example                 # template for your local .env (no real secrets)
├── .dockerignore / .gitignore
├── README.md
├── scripts/                     # Python package
│   ├── main.py                  #   CLI: run | check | extract | load | profile | transform | quality | bad-data-test
│   │                            #        + [P4] clean | load-core | counts (the Kestra tasks)
│   ├── config.py / logger.py / columns.py / database.py          [P2, shared]
│   ├── extract.py / load_staging.py / profiling.py               [P2 ingestion]
│   ├── cleaning.py              #   [P3] 23 cleaning rules (pure Python, unit-tested)
│   ├── validation.py            #   [P3] gate 1: pre-load validation P01-P10
│   ├── load_core.py             #   [P3] one-transaction load of the star schema + quality gate
│   ├── quality_checks.py        #   [P3] gate 2: runs sql/quality_checks.sql, fail-fast
│   ├── transformation.py        #   [P3] orchestrator of the transform command, run log, reports
│   ├── bad_data_test.py         #   [P3] Scenario B: planted errors must be caught (exit 3)
│   ├── requirements.txt
│   └── README.md
├── sql/
│   ├── schema.sql               # [P1] schemas, fact + 6 dimension tables, PK/FK/CHECK (runs automatically)
│   ├── views.sql                # [P1] analytics views for Q1–Q3 (runs automatically)
│   ├── ingestion_runs.sql       # [P2] run log table staging.ingestion_runs
│   ├── verify_raw_load.sql      # [P2] verification queries for the raw load
│   ├── phase3_schema.sql        # [P3] extra constraints + audit tables (runs automatically)
│   ├── transformations.sql      # [P3] clean file -> dimensions -> fact (named steps, LEFT JOINs)
│   ├── quality_checks.sql       # [P3] 40 post-load checks with thresholds and PASS/FAIL
│   ├── analytical_queries.sql   # [P3] documented JOIN / GROUP BY / HAVING / CASE queries for Q1–Q3
│   ├── relationships.sql        # [P3] demo: list every PK/FK/CHECK + raw vs clean counts
│   └── idempotency_check.sql    # [P4] row counts + duplicate / orphan-key checks (before/after a re-run)
├── tests/                       # unit tests (no database or internet needed): P2 + P3 + P4
├── docs/
│   ├── proposal.md / proposal.pdf, architecture.png/.svg, data_dictionary.md, video_script.md   [P1]
│   ├── phase2_notes.md, phase2_defense_guide.md, phase2_testing_report.md                       [P2]
│   ├── phase3_notes.md          # [P3] technical notes (11 sections)
│   ├── phase3_defense_guide.md  # [P3] Egyptian Arabic + English, every topic the TA can ask
│   ├── phase3_testing_report.md # [P3] what was tested and how
│   ├── er_diagram.png/.svg/.dot # [P3] ER diagram
│   ├── test_logs/               # [P3] real PASS/FAIL console logs (sandbox, synthetic data); phase4/ [P4]
│   ├── phase4_notes.md, phase4_defense_guide.md, screenshots/phase4/                             [P4]
│   └── *_report.md/.json        # generated by the pipeline: profiling, cleaning, quality, analytics, bad-data test
├── data/raw/                    # [P2] downloaded CSV files (ignored by Git)
├── data/clean/                  # [P3] cleaned + rejected CSV files before loading (ignored by Git)
├── logs/                        # ingestion.log, runs.jsonl (ignored by Git)
└── flows/                       # [P4] Kestra flows, loaded automatically by the kestra service
    ├── main_pipeline.yaml       #   ingestion -> cleaning -> postgres_loading -> sql_quality_checks -> row_counts
    ├── main_failure_demo.yaml   #   safe failure demo (bad-data test on isolated copies)
    └── README.md
```

## 7. Prerequisites

* **Docker Desktop** (Windows / macOS) or **Docker Engine + Compose plugin** (Linux). Compose must be **v2.24 or newer**, because `docker-compose.yml` uses an inline `configs.content` block. Check:
  ```bash
  docker --version
  docker compose version
  ```
* **Git**
* Free ports **5432** (PostgreSQL) and **5050** (pgAdmin). You can change them in `.env`.
* **Internet access** to `data.cityofchicago.org` for the download, plus **about 2.5 GB of free disk**: up to 3 landing files of a few hundred MB each, and roughly 0.7 GB inside the database.

## 8. Installation

```bash
git clone https://github.com/Zeko0Z/chicago-crash-analytics.git
cd chicago-crash-analytics
```

## 9. Configure the `.env` file

The `.env` file holds your passwords. It stays on your computer and is **never committed** (it is in `.gitignore`).

1. Copy the template:
   ```bash
   cp .env.example .env          # macOS / Linux / Git Bash
   copy .env.example .env        # Windows Command Prompt or PowerShell
   ```
2. Open `.env` in a text editor and change at least:
   * `POSTGRES_PASSWORD` – a strong password for the database
   * `PGADMIN_DEFAULT_EMAIL` – the e-mail you will use to log in to pgAdmin
   * `PGADMIN_DEFAULT_PASSWORD` – the pgAdmin login password
3. Optional: change `POSTGRES_PORT` (e.g. to `5433`) if PostgreSQL is already installed on your computer, or `PGADMIN_PORT` if 5050 is busy.
4. Optional Phase 2 settings (the defaults work):

   | Variable | Default | Meaning |
   |---|---|---|
   | `SOURCE_CSV_URL` | official CSV export | Where the pipeline downloads from |
   | `SOCRATA_APP_TOKEN` | empty | Optional free portal token (higher rate limits) |
   | `HTTP_READ_TIMEOUT` / `HTTP_MAX_RETRIES` | 300 s / 3 | Download timeout and attempts |
   | `RAW_KEEP_FILES` | 3 | Landing files kept in `data/raw` (0 = all) |
   | `LOAD_MIN_ROW_RATIO` | 0.9 | Refuse a file with fewer rows than 90 % of the current snapshot |
   | `IGNORE_UNKNOWN_COLUMNS` | false | If the City adds a column: stop (false) or skip it (true) |
   | `LOG_LEVEL` | INFO | Console log level |
   | `MAX_REJECT_RATIO` | 0.01 | Phase 3: stop when more than 1 % of raw rows are rejected (gate 1 P09 + check RC05) |
   | `CLEAN_KEEP_FILES` | 2 | Phase 3: cleaned / rejected CSV files kept in `data/clean` |
   | `DB_HOST` / `DB_PORT` | localhost / `POSTGRES_PORT` | Only for running Python **outside** Docker |

5. **Phase 4 (Kestra) – required.** Set them before `docker compose up` (Compose stops with `Set KESTRA_DB_PASSWORD in .env` otherwise):

   | Variable | Example in `.env.example` | Meaning |
   |---|---|---|
   | `KESTRA_ADMIN_EMAIL` | `admin@example.com` | Kestra UI login (must look like an e-mail address) |
   | `KESTRA_ADMIN_PASSWORD` | placeholder | Kestra UI password: at least 8 characters, an upper-case letter and a digit |
   | `KESTRA_DB_PASSWORD` | placeholder | password of Kestra's own metadata database (`kestra_postgres`) |
   | `KESTRA_DB_USER` | `kestra` | user of that database |
   | `KESTRA_PORT` | `8080` | Kestra UI port on your computer |

6. Check that Git ignores the file:
   ```bash
   git check-ignore -v .env      # should print: .gitignore:2:.env  .env
   ```

If a required value is missing, `docker compose` stops with a message such as `required variable POSTGRES_PASSWORD is missing a value`.

## 10. Start the database containers

```bash
docker compose up -d
docker compose ps          # wait until postgres shows "healthy"
```

The first start downloads the images and creates the database. On the **first start only** (empty volume), PostgreSQL runs `sql/schema.sql`, `sql/views.sql` and `sql/ingestion_runs.sql` automatically. `docker compose up -d` starts PostgreSQL, pgAdmin and, since Phase 4, **Kestra** with its metadata database (use `docker compose up -d --build` the first time, to build the Kestra image). The ingestion and transform jobs never start by accident: Kestra runs the pipeline only when you click Execute or at the daily schedule (03:00 Cairo; missed runs are not replayed).

> Coming from Phase 1? Run `docker compose up -d` once after pulling the new code. Compose recreates the `postgres` container with the Phase 2 settings. Your data volume is kept. The pipeline creates the new `staging.ingestion_runs` table itself.

## 11. Run the ingestion pipeline

Build the image (first time, or after code changes), then run the job:

```bash
docker compose build ingestion
docker compose run --rm ingestion            # full pipeline: check -> extract -> load -> profile
```

`docker compose run` starts PostgreSQL first if needed, and waits until it is **healthy**. `--rm` removes the job container when it finishes. You see the logs live. A run ends with a **PIPELINE SUMMARY** (status, timestamps, duration, source URL, source status, records fetched, rows loaded, database status, error).

Duration: the download is a few hundred MB, so it takes about 1–10 minutes depending on your internet. The load takes about 15–60 s and profiling about 1–3 minutes.

| Command | What it does |
|---|---|
| `docker compose run --rm ingestion` | Full pipeline (`run`) |
| `docker compose run --rm ingestion run --skip-profile` | Download + load, no profiling |
| `docker compose run --rm ingestion check` | Only test the source API, the CSV header and the database connection |
| `docker compose run --rm ingestion extract` | Only download + validate into `data/raw` (no database needed) |
| `docker compose run --rm ingestion load` | Load the newest file already in `data/raw` (**no internet needed**) |
| `docker compose run --rm ingestion load --file data/raw/<file>.csv` | Load a specific landing file |
| `docker compose run --rm ingestion profile` | Only profile `staging.crashes_raw` |
| add `--force` to `run`/`load` | Accept a file much smaller than the current snapshot |

Exit code: `0` = success, `1` = failure.

**Loading strategy: full refresh.** Each load replaces the whole content of `staging.crashes_raw` inside one transaction (`TRUNCATE` + `COPY`, then `COMMIT`). If anything fails, PostgreSQL rolls back and the previous snapshot stays. Re-running never creates duplicates. See [`docs/phase2_notes.md`](docs/phase2_notes.md) §5 for the trade-offs.

Outputs:
* `data/raw/crashes_<run_id>.csv`: the untouched download, plus `.manifest.json` (URL, size, SHA-256, record count)
* `staging.crashes_raw`: the 49 source columns as TEXT, plus `_source_file` and `_loaded_at`
* `staging.ingestion_runs`: one row per run
* `logs/ingestion.log` and `logs/runs.jsonl`
* `docs/profiling_report.md` / `.json` and the summary block in `docs/phase2_notes.md`

## 12. Verify the load in the database

These commands work in **PowerShell, CMD and bash**. The `postgres` container knows the user and database from `.env`, so you don't need to type them.

```bash
# Row count
docker compose exec postgres psql -c "SELECT count(*) FROM staging.crashes_raw;"

# Full verification: rows, source file, load time, last runs, reconciliation, TEXT types, sample rows
docker compose exec postgres psql -f /sql/verify_raw_load.sql

# Phase 3 post-load quality checks (after `transform`; see section 14)
docker compose exec postgres psql -c "SET search_path TO core, staging, public" -f /sql/quality_checks.sql
```

In **pgAdmin** (http://localhost:5050): **Servers → Chicago Crashes (Docker) → Databases → chicago_crashes → Schemas → staging → Tables → crashes_raw** → right-click → **View/Edit Data → First 100 Rows**. Or open **Tools → Query Tool** and run:

```sql
SELECT count(*), max(_loaded_at), max(_source_file) FROM staging.crashes_raw;
SELECT * FROM staging.ingestion_runs ORDER BY started_at DESC;
```

## 13. Raw data profiling

Profiling runs automatically at the end of `run` and `load`. To run it alone:

```bash
docker compose run --rm ingestion profile
```

It only reads `staging.crashes_raw`. It writes:
* [`docs/profiling_report.md`](docs/profiling_report.md): readable report (missing values per column, duplicates, unexpected labels, data types, dates, numbers, out-of-range and consistency rules, with examples)
* `docs/profiling_report.json`: every number, machine-readable
* the summary block in [`docs/phase2_notes.md`](docs/phase2_notes.md) §8a (replaced on every run)

**Commit these files after your first real run.** They are the verified profiling results for the submission.

## 14. Phase 3 – run the cleaning, modeling and quality pipeline

Prerequisite: `staging.crashes_raw` holds the raw snapshot (section 11). If it is empty, `transform` stops at once with a clear message (exit 1). Then:

```bash
docker compose build transform               # same image as ingestion (rebuild after code changes)
docker compose run --rm transform            # Scenario A: clean -> gate 1 -> load -> gate 2 -> views
```

What happens (full details in [`docs/phase3_notes.md`](docs/phase3_notes.md)):

1. The raw rows are read **read-only**, ordered by `crash_record_id`, 5,000 at a time (constant memory).
2. **Cleaning** (23 rules, [`DATA_QUALITY.md`](DATA_QUALITY.md) §2) writes `data/clean/crashes_clean_<run>.csv` and `crashes_rejected_<run>.csv`.
3. **Gate 1 – pre-load validation** (P01–P10) checks columns, types, required fields, uniqueness and `raw = clean + rejected`. FAIL → **exit 2**, nothing is loaded.
4. **Load in one transaction**: COPY into a typed temp table, then new labels into the 6 dimensions, then `core.crashes` (TRUNCATE + INSERT with LEFT JOINs), then rejected rows into `staging.crashes_rejected`.
5. **Gate 2 – 40 post-load SQL checks** (PK, FK, null thresholds, numeric ranges, raw vs clean) run **before COMMIT**. A mandatory FAIL → **ROLLBACK**, **exit 3**, and the old data stays.
6. Only after a PASS: COMMIT, then the analytical views are queried.

| Command | What it does | Exit code |
|---|---|---|
| `docker compose run --rm transform` | full Phase 3 pipeline (Scenario A) | 0 ok · 2 gate 1 · 3 gate 2 · 1 error |
| `docker compose run --rm transform quality` | post-load quality checks on the current data | 0 / 3 |
| `docker compose run --rm transform bad-data-test` | Scenario B: planted bad data, must FAIL and halt | **3 = expected** |

Duration on 1.1 M rows (sandbox test, synthetic data): 2 min 47 s in total — cleaning 1 min 17 s, pre-load validation 23 s, load + quality gate 1 min 3 s. Peak memory: 43 MB (the rows are streamed, never held in memory together). Expect different times on your PC.

Generated outputs (commit them after your real run):

| File | Content |
|---|---|
| `docs/cleaning_report.md` | raw → clean → rejected counts and values fixed per rule |
| `docs/quality_report.md` | PASS/FAIL table of the quality gate |
| `docs/analytics_report.md` | top answers for Q1–Q3 |
| `docs/bad_data_test_report.md` | result of Scenario B |
| `docs/cleaning_report_failed.md`, `docs/quality_report_failed.md` | only after a failed run: the evidence of that run (the last good reports are not overwritten) |
| `docs/phase3_notes.md` | the two summary blocks are filled in |

In the database the same information is in `staging.cleaning_runs`, `staging.crashes_rejected` and `staging.quality_check_results`.

## 15. Verify the relational model (PK / FK / raw vs clean)

```bash
docker compose exec postgres psql -f /sql/relationships.sql   # every PK, FK, CHECK + raw vs clean counts
docker compose exec postgres psql -c "SELECT count(*) FROM core.crashes;"
docker compose exec postgres psql -c "SELECT run_id, status, raw_rows, clean_rows, rejected_rows FROM staging.cleaning_runs ORDER BY started_at DESC LIMIT 3;"
```

In **pgAdmin**: **chicago_crashes → Schemas → core → Tables → crashes → Constraints** shows the primary key, the 7 foreign keys and the CHECK constraints. The ER diagram is [`docs/er_diagram.png`](docs/er_diagram.png).

## 16. Analytical SQL (JOINs and views for the three questions)

```bash
docker compose exec postgres psql -f /sql/analytical_queries.sql     # documented JOIN / GROUP BY / HAVING / CASE queries
docker compose exec postgres psql -c "SELECT * FROM analytics.v_q1_injury_rate_by_day_hour ORDER BY injury_rate_rank LIMIT 5;"
docker compose exec postgres psql -c "SELECT * FROM analytics.v_q2_cause_severity ORDER BY severity_rank LIMIT 5;"
docker compose exec postgres psql -c "SELECT * FROM analytics.v_q3_weather_lighting_risk ORDER BY relative_injury_risk DESC LIMIT 5;"
```

Each query in `analytical_queries.sql` states what it calculates, which tables it uses, why the JOIN is needed (or why none is needed), and which question it answers.

## 17. Data quality testing (PASS / FAIL)

```powershell
docker compose run --rm transform                 # Scenario A -> every mandatory check PASS, exit 0
docker compose run --rm transform bad-data-test   # Scenario B -> FAIL + "PIPELINE HALTED", exit 3
echo $LASTEXITCODE                                # PowerShell: 3
```

**Scenario B** never touches the real data. It works on three isolated copies:
- a corrupted copy of 200 clean rows, which Gate 1 must catch;
- a separate schema `qa_test` with 1,000 copied rows and planted errors (duplicate PK, negative injuries, orphan FK), which Gate 2 must catch;
- a constrained copy of the fact table, where PostgreSQL must reject the same rows.

At the end `qa_test` is dropped, and the log confirms the production row counts are unchanged.

Every rule, threshold and example log is in [`DATA_QUALITY.md`](DATA_QUALITY.md). The sandbox logs are in [`docs/test_logs/`](docs/test_logs/README.md).

## 18. Phase 4 – orchestration with Kestra

Kestra runs the existing pipeline commands as one flow. Details, design decisions and test results: [`docs/phase4_notes.md`](docs/phase4_notes.md).

```
Chicago Data Portal -> [Kestra] ingestion -> staging.crashes_raw -> cleaning (Gate 1) -> postgres_loading (core, Gate 2 before COMMIT)
                    -> sql_quality_checks -> row_counts                       -> analytics views (Q1-Q3)
```

**1. Configure and start** (once): add the `KESTRA_*` lines of `.env.example` to your `.env` (Kestra password: at least 8 characters, an upper-case letter and a digit), then

```bash
docker compose up -d --build     # postgres, pgadmin, kestra_postgres, kestra
docker compose ps                # postgres + kestra_postgres "healthy", kestra "running"
docker compose logs -f kestra    # wait until the server has started (Ctrl+C to leave)
```

**2. Open the UI:** http://localhost:8080 (port `KESTRA_PORT`), log in with `KESTRA_ADMIN_EMAIL` / `KESTRA_ADMIN_PASSWORD`.

**3. The flow:** Flows → namespace `chicago.crashes` → `main_pipeline`. It is loaded automatically from `flows/main_pipeline.yaml` when Kestra starts (folder `./flows` is mounted and watched; file names must start with `main_`). Fallback: Flows → Create → paste the file.

**4. Run it manually:** **Execute** → `ingestion_mode`: `download` (fresh export from the portal) or `reuse_last_file` (reload the newest file in `data/raw`, no internet) → **Execute**.

| # | Task | Command it runs | Fails with |
|---|---|---|---|
| 1 | `ingestion` | `python -m scripts.main run` (or `load`) | 1 |
| 2 | `cleaning` | `python -m scripts.main clean` | 2 (Gate 1) or 1 |
| 3 | `postgres_loading` | `python -m scripts.main load-core` | 3 (Gate 2, rolled back) or 1 |
| 4 | `sql_quality_checks` | `python -m scripts.main quality` | 3 |
| 5 | `row_counts` | `python -m scripts.main counts` | 1 if a duplicate / orphan check is not 0 |

**5. Scheduling:** trigger `daily_schedule`, cron `0 3 * * *`, timezone `Africa/Cairo` (every day at 03:00). Change `cron` in the flow file, or disable it with `disabled: true` / the flow's **Triggers** tab. Missed schedules are not replayed.

**6. Monitor:** Executions → open a run → **Topology** (green/red task boxes in order), **Gantt** (durations), **Logs** (filter by task or by level ERROR), **Outputs** (row counts and report files). A failed task is red, the later tasks are not run, and the `errors` branch logs which task failed.

**7. Verify idempotency:** run the counts, execute the flow, run the counts, execute again, run the counts. Every data count must be identical; only the two run-log tables grow by 1.

```bash
docker compose exec postgres psql -f /sql/idempotency_check.sql
docker compose exec postgres psql -c "SELECT count(*), count(DISTINCT crash_record_id) FROM core.crashes;"
```

**8. Safe failure demo:** execute the flow `failure_demo`. Its second task runs the bad-data test on isolated copies and fails with exit code 3; production data is not changed (its counts before and after are equal). Then run `main_pipeline` again to show the recovery.

The new commands also work without Kestra: `docker compose run --rm transform clean`, `… load-core`, `… counts`.

## 19. Run the tests

The unit tests need no database and no internet:

```bash
docker compose run --rm --entrypoint python ingestion -m pytest -q    # inside Docker
python -m pytest -q                                                    # or locally (Python 3.11+)
```

100 tests: the Phase 2 ingestion tests plus Phase 3 `test_cleaning.py` (every rule), `test_validation.py` (gate 1 PASS/FAIL) and `test_data_quality.py` (gate 2 fail-fast logic, SQL structure), plus Phase 4 `test_phase4.py` (hand-off between the Kestra tasks, flow files, Compose wiring; the flow/Compose checks need PyYAML and are skipped inside the pipeline image). What was tested, and how: [`docs/phase2_testing_report.md`](docs/phase2_testing_report.md), [`docs/phase3_testing_report.md`](docs/phase3_testing_report.md), [`docs/phase4_notes.md`](docs/phase4_notes.md) §12.

## 20. Access pgAdmin

1. Open **http://localhost:5050** (or your `PGADMIN_PORT`).
2. Log in with `PGADMIN_DEFAULT_EMAIL` and `PGADMIN_DEFAULT_PASSWORD` from your `.env`.
3. In the left panel, open **Servers → Chicago Crashes (Docker)**. The server is already registered, generated from `.env`. Enter the `POSTGRES_PASSWORD` (tick *Save password* if you want).
4. Open **Databases → chicago_crashes → Schemas**. You should see `analytics`, `core` and `staging`.

> pgAdmin can take 20–60 seconds to start the first time. Refresh the page if it does not load.

To add the server manually (**Object → Register → Server**):

| Field | Value |
|---|---|
| Name | anything, e.g. `Chicago Crashes` |
| Host name/address | `postgres` ← the Docker service name, **not** `localhost` |
| Port | `5432` ← the port inside Docker, even if you changed `POSTGRES_PORT` |
| Maintenance database | value of `POSTGRES_DB` |
| Username | value of `POSTGRES_USER` |
| Password | value of `POSTGRES_PASSWORD` |

Why `postgres` and not `localhost`? pgAdmin and the ingestion job each run in their own container. Inside a container, `localhost` means that container itself. All containers share the `crashes_net` network, where the database is reachable by its service name `postgres`.

## 21. Run the Python scripts without Docker (optional)

```bash
python -m venv .venv
.venv\Scripts\activate                  # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r scripts/requirements.txt
python -m scripts.main check            # uses DB_HOST=localhost and POSTGRES_PORT from .env
python -m scripts.main run
python -m scripts.main transform        # Phase 3
```

## 22. Stop the containers and how volumes work

```bash
docker compose stop        # pause the containers, keep everything
docker compose start       # start them again
docker compose down        # remove containers and network, KEEP the data volumes
docker compose down -v     # ⚠ remove containers AND volumes = delete all database data
```

* PostgreSQL stores its files in the named volume **`crashes_postgres_data`** (`/var/lib/postgresql/data`). pgAdmin stores its settings in **`crashes_pgadmin_data`**. Kestra (Phase 4) stores its execution history in **`crashes_kestra_postgres_data`** and its task outputs in **`crashes_kestra_data`**.
* Volumes live outside the containers, so `down` + `up -d` keeps your 1.1 M rows. Only `down -v` deletes them.
* The pipeline jobs use **bind mounts** instead: `./data/raw` (ingestion), `./data/clean` (transform), `./logs` and `./docs` on your computer. Their files stay there after the container exits.
* `sql/schema.sql`, `sql/views.sql`, `sql/ingestion_runs.sql` and `sql/phase3_schema.sql` run **only when the data volume is empty**. A volume from Phase 1 or 2 is upgraded automatically: `transform` applies `phase3_schema.sql` (idempotent) at every run. To apply the files by hand:
  ```bash
  docker compose exec postgres psql -f /sql/schema.sql
  docker compose exec postgres psql -f /sql/views.sql
  ```
* PostgreSQL saves `POSTGRES_PASSWORD` only on the first start. Changing `.env` later does not change the password of an existing volume.

## 23. Security notes

* Credentials come only from `.env`, and nothing secret is in Git. The ingestion container receives only the database variables it needs (no pgAdmin password).
* Ports are bound to `127.0.0.1`, so other computers on your network cannot reach the database or pgAdmin.
* PostgreSQL uses `scram-sha-256` password authentication.
* Kestra (Phase 4): the UI/API needs a login (`KESTRA_ADMIN_EMAIL` / `KESTRA_ADMIN_PASSWORD`), is bound to `127.0.0.1`, and the unauthenticated management port 8081 is not published. Flow files contain no credentials: the tasks inherit the database settings from the container environment. Kestra runs as its non-root user, with `scripts/` and `sql/` mounted read-only, and without access to the Docker socket.
* The pipeline containers run as a non-root user. The `/sql` folder is mounted read-only into `postgres`.
* The bad-data test uses its own schema `qa_test`. It never writes to `core` or `staging.crashes_raw`, and it drops `qa_test` at the end.
* Raw data files and logs are excluded from Git (`data/raw/*`, `logs/*`, `*.csv`).

## 24. Troubleshooting

| Problem | Fix |
|---|---|
| `port is already allocated` | Change `POSTGRES_PORT` or `PGADMIN_PORT` in `.env`, then `docker compose up -d`. |
| `required variable ... is missing a value` | You have no `.env`, or a value is empty. Repeat step 9. |
| `configs.pgadmin_servers Additional property content is not allowed` | Your Docker Compose is too old. Update Docker Desktop (Compose v2.24+). |
| pgAdmin / pipeline: `password authentication failed` | The volume was created with an older password. Use that one, or reset with `docker compose down -v`. |
| `Table staging.crashes_raw does not exist` | The volume was created without the schema: `docker compose exec postgres psql -f /sql/schema.sql`. |
| `Download failed after 3 attempts` | No internet or the portal is busy. Try later, increase `HTTP_READ_TIMEOUT`, or use `load` with a file already in `data/raw`. |
| `CSV header does not match staging.crashes_raw` | The City changed the columns (schema drift). Read the message. Add the new column to `sql/schema.sql` + `scripts/columns.py`, or set `IGNORE_UNKNOWN_COLUMNS=true`. |
| `Refusing to replace ... rows with only ... rows` | The new file is much smaller (likely a partial export). Check it. Use `--force` only if the drop is real. |
| `Another load is running right now` | Wait for the other run to finish (advisory lock). |
| Git Bash turns `/sql/...` into `C:/Program Files/Git/sql/...` | Use PowerShell or CMD, or write `//sql/verify_raw_load.sql` in Git Bash. |
| Linux: `Permission denied` in `data/raw` or `logs` | The container user is uid 1000: `sudo chown -R 1000:1000 data logs docs`. |
| `transform`: exit code 2, `PIPELINE HALTED at pre-load validation` | Gate 1 found a problem in the cleaned file (see the `[FAIL] Pnn` line). Nothing was loaded. Often a format change in a new raw snapshot. |
| `transform`: exit code 3, `The load was ROLLED BACK` | A mandatory post-load check failed (see the `[FAIL]` lines and `docs/quality_report_failed.md`). `core` still has the previous good data. |
| `quality`: `RC06 ... FAIL` | A new raw snapshot was ingested but not transformed yet. Run `docker compose run --rm transform`. |
| `transform`: `staging.crashes_raw is empty` (exit 1) | Phase 2 has not loaded the raw data yet: `docker compose run --rm ingestion`, then run `transform` again. |
| `bad-data-test`: `No clean file in data/clean` | Run Scenario A (`docker compose run --rm transform`) first. |
| `Set KESTRA_DB_PASSWORD in .env` (any `docker compose` command) | Your `.env` is from Phase 3. Add the `KESTRA_*` lines from `.env.example`. |
| Kestra UI does not open / login refused | Wait for `docker compose logs kestra` to show the server is started. The login is `KESTRA_ADMIN_EMAIL` / `KESTRA_ADMIN_PASSWORD`; the password needs ≥ 8 characters, an upper-case letter and a digit. Port busy: change `KESTRA_PORT`. |
| `main_pipeline` not in the Flows list | File names in `flows/` must start with `main_`. Check `docker compose logs kestra` for a parsing error, or restart Kestra after editing (`docker compose restart kestra`). Fallback: Flows → Create → paste the YAML. |
| Kestra task `postgres_loading`: `hand-off … not found` / `changed after cleaning` / `already loaded` | Run the whole flow again: the cleaning task prepares a new hand-off. Nothing was changed in the database. |
| Kestra containers stop or are very slow | Give Docker at least 4 GB of memory (Docker Desktop → Settings → Resources). |
| `[WARN]` lines | Warning rules (NR10, NL08, CV04) never halt the pipeline. They report known source issues. |

## 25. Windows quick reference (PowerShell, from the project folder)

```powershell
copy .env.example .env                                   # then edit .env (passwords)
docker compose up -d                                     # PostgreSQL + pgAdmin
docker compose ps                                        # wait for "healthy"
docker compose build transform                           # build the pipeline image (ingestion + transform)
docker compose run --rm ingestion check                  # test source + database
docker compose run --rm ingestion                        # Phase 2: raw ingestion
docker compose run --rm transform                        # Phase 3: clean -> validate -> star schema -> quality gate
docker compose run --rm transform bad-data-test          # Phase 3: Scenario B (exit 3 expected)
echo $LASTEXITCODE
docker compose exec postgres psql -f /sql/relationships.sql
docker compose exec postgres psql -f /sql/analytical_queries.sql
docker compose exec postgres psql -f /sql/verify_raw_load.sql
docker compose exec postgres psql -c "SELECT count(*) FROM staging.crashes_raw;"
docker compose run --rm ingestion profile                # profiling only
docker compose run --rm --entrypoint python ingestion -m pytest -q   # unit tests
Get-Content logs\ingestion.log -Tail 40                  # last log lines
docker compose up -d --build                             # Phase 4: + Kestra (http://localhost:8080)
docker compose logs -f kestra                            # Kestra server log
docker compose exec postgres psql -f /sql/idempotency_check.sql   # counts before/after a flow run
docker compose run --rm transform clean                  # the Kestra tasks, by hand: clean, load-core, counts
docker compose down                                      # stop (data is kept)
```

## 26. Roadmap

| Phase | Deliverable |
|---|---|
| 1 | Proposal, architecture, schema, Docker environment ✔ |
| 2 | Python ingestion into `staging`, raw landing files, run log, profiling ✔ |
| 3 | Python cleaning + pre-load validation, star schema in `core`, JOIN queries and views, automated quality gates, PASS/FAIL tests ✔ |
| **4** | **Kestra in Docker Compose, end-to-end flow `main_pipeline` (ingestion → cleaning → loading → quality checks), daily schedule, idempotent re-runs, safe failure demo ✔ ← this submission** |
| later | Dashboard on the `analytics` views; failure notifications (e-mail/Slack) in the flow's `errors` branch |

## 27. Data licence and attribution

Data: City of Chicago, *Traffic Crashes – Crashes*, provided under the Terms of Use linked on the dataset page (https://data.cityofchicago.org/d/85ca-t3if). The data are provisional and may change as reports are amended.
