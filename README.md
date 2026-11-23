# Chicago Traffic Crash Analytics – Data Engineering Project

> **Status: Phase 2 (ingestion + raw storage + profiling).** Phase 1 built the PostgreSQL schema, the quality checks and a Docker environment with PostgreSQL and pgAdmin. Phase 2 adds a containerised **Python ingestion pipeline**. It downloads the official dataset, stores an untouched copy in the raw layer (`data/raw` + `staging.crashes_raw`), logs every run, and profiles the raw data. Kestra orchestration and cleaning into `core` come in Phase 3. The dashboard comes in Phase 4.

---

## 1. Project overview

Chicago records about one traffic crash every few minutes. This project builds an end-to-end data pipeline that collects the City of Chicago's public crash data, stores it in a well-designed PostgreSQL database, and answers three questions about **when**, **why** and **in which conditions** crashes cause injuries.

- Proposal (Phase 1): [`docs/proposal.pdf`](docs/proposal.pdf) (source: [`docs/proposal.md`](docs/proposal.md))
- Phase 2 technical notes: [`docs/phase2_notes.md`](docs/phase2_notes.md)
- Phase 2 defense guide: [`docs/phase2_defense_guide.md`](docs/phase2_defense_guide.md)
- Phase 2 testing report: [`docs/phase2_testing_report.md`](docs/phase2_testing_report.md)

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
| 3 | PostgreSQL | Stores raw (`staging`), clean (`core`) and reporting (`analytics`) data. | **1 – built** |
| 4 | Kestra | Schedules ingestion daily, runs SQL transforms into `core` and quality checks, retries on failure. | 3 |
| 5 | Dashboard | Shows the three questions as charts using the `analytics` views. | 4 |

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

## 5. Technologies

| Tool | Version | Used for |
|---|---|---|
| Docker + Docker Compose | Compose **v2.24 or newer** | Running PostgreSQL, pgAdmin and the ingestion job |
| PostgreSQL | 16 (`postgres:16-alpine`, official image) | Database (profiling uses PG 16 `pg_input_is_valid`) |
| pgAdmin 4 | 9.x (`dpage/pgadmin4:9`) | Web UI for the database |
| Python | 3.12 in Docker (`python:3.12-slim`); 3.11+ to run locally | Ingestion pipeline |
| requests / psycopg 3 / python-dotenv | see [`scripts/requirements.txt`](scripts/requirements.txt) | HTTP download / PostgreSQL driver + COPY / `.env` loading |
| pytest | 8+ | Unit tests in `tests/` |
| Kestra | (Phase 3) | Orchestration |
| Dashboard tool | to be chosen in Phase 4 (e.g. Metabase or Apache Superset) | Visualization |
| Git + GitHub | – | Version control |

## 6. Repository structure

```
chicago-crash-analytics/
├── Dockerfile                   # [P2] image of the ingestion job (python:3.12-slim)
├── docker-compose.yml           # postgres + pgadmin [P1] + ingestion [P2]
├── .env.example                 # template for your local .env (no real secrets)
├── .dockerignore / .gitignore
├── README.md
├── scripts/                     # [P2] Python ingestion package
│   ├── main.py                  #   CLI: run | check | extract | load | profile
│   ├── config.py                #   settings from environment / .env
│   ├── logger.py                #   console + file logging, run summary
│   ├── columns.py               #   49-column contract, header mapping
│   ├── extract.py               #   API pre-flight + streamed CSV download + validation
│   ├── database.py              #   psycopg 3 connection, run log, advisory lock
│   ├── load_staging.py          #   full refresh with COPY in one transaction
│   ├── profiling.py             #   read-only data profiling
│   ├── requirements.txt
│   └── README.md
├── sql/
│   ├── schema.sql               # [P1] schemas, tables, keys, indexes (runs automatically)
│   ├── views.sql                # [P1] analytics views for Q1–Q3 (runs automatically)
│   ├── quality_checks.sql       # [P1] 20 data quality checks
│   ├── ingestion_runs.sql       # [P2] run log table staging.ingestion_runs
│   └── verify_raw_load.sql      # [P2] verification queries for the raw load
├── tests/                       # [P2] unit tests (no database or internet needed)
├── docs/
│   ├── proposal.md / proposal.pdf, architecture.png/.svg, data_dictionary.md, video_script.md   [P1]
│   ├── phase2_notes.md          # [P2] technical notes
│   ├── phase2_defense_guide.md  # [P2] questions and answers for the lab evaluation
│   ├── phase2_testing_report.md # [P2] what was tested and how
│   └── profiling_report.md/.json# [P2] generated by the profiler (after your first run)
├── data/raw/                    # [P2] landing zone for downloaded CSV files (ignored by Git)
├── logs/                        # [P2] ingestion.log, runs.jsonl (ignored by Git)
└── flows/README.md              # plan for the Phase 3 Kestra flows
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
   | `DB_HOST` / `DB_PORT` | localhost / `POSTGRES_PORT` | Only for running Python **outside** Docker |

5. Check that Git ignores the file:
   ```bash
   git check-ignore -v .env      # should print: .gitignore:2:.env  .env
   ```

If a required value is missing, `docker compose` stops with a message such as `required variable POSTGRES_PASSWORD is missing a value`.

## 10. Start the database containers

```bash
docker compose up -d
docker compose ps          # wait until postgres shows "healthy"
```

The first start downloads the images and creates the database. On the **first start only** (empty volume), PostgreSQL runs `sql/schema.sql`, `sql/views.sql` and `sql/ingestion_runs.sql` automatically. `docker compose up -d` starts **only PostgreSQL and pgAdmin**. The ingestion job never starts by accident.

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

# Phase 1 data quality checks (the staging checks A01-A06 now run on real data;
# C01 fails until Phase 3 fills core.crashes - that is expected)
docker compose exec postgres psql -f /sql/quality_checks.sql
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

## 14. Run the tests

The unit tests need no database and no internet:

```bash
docker compose run --rm --entrypoint python ingestion -m pytest -q    # inside Docker
python -m pytest -q                                                    # or locally (Python 3.11+)
```

What was tested, and how, is in [`docs/phase2_testing_report.md`](docs/phase2_testing_report.md).

## 15. Access pgAdmin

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

## 16. Run the Python scripts without Docker (optional)

```bash
python -m venv .venv
.venv\Scripts\activate                  # Windows   (macOS/Linux: source .venv/bin/activate)
pip install -r scripts/requirements.txt
python -m scripts.main check            # uses DB_HOST=localhost and POSTGRES_PORT from .env
python -m scripts.main run
```

## 17. Stop the containers and how volumes work

```bash
docker compose stop        # pause the containers, keep everything
docker compose start       # start them again
docker compose down        # remove containers and network, KEEP the data volumes
docker compose down -v     # ⚠ remove containers AND volumes = delete all database data
```

* PostgreSQL stores its files in the named volume **`crashes_postgres_data`** (`/var/lib/postgresql/data`). pgAdmin stores its settings in **`crashes_pgadmin_data`**.
* Volumes live outside the containers, so `down` + `up -d` keeps your 1.1 M rows. Only `down -v` deletes them.
* The ingestion job uses **bind mounts** instead: `./data/raw`, `./logs` and `./docs` on your computer. Its files stay there after the container exits.
* `sql/schema.sql`, `sql/views.sql` and `sql/ingestion_runs.sql` run **only when the data volume is empty**. To apply them by hand:
  ```bash
  docker compose exec postgres psql -f /sql/schema.sql
  docker compose exec postgres psql -f /sql/views.sql
  ```
* PostgreSQL saves `POSTGRES_PASSWORD` only on the first start. Changing `.env` later does not change the password of an existing volume.

## 18. Security notes

* Credentials come only from `.env`, and nothing secret is in Git. The ingestion container receives only the database variables it needs (no pgAdmin password).
* Ports are bound to `127.0.0.1`, so other computers on your network cannot reach the database or pgAdmin.
* PostgreSQL uses `scram-sha-256` password authentication.
* The ingestion container runs as a non-root user. The `/sql` folder is mounted read-only into `postgres`.
* Raw data files and logs are excluded from Git (`data/raw/*`, `logs/*`, `*.csv`).

## 19. Troubleshooting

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

## 20. Windows quick reference (PowerShell, from the project folder)

```powershell
copy .env.example .env                                   # then edit .env (passwords)
docker compose up -d                                     # PostgreSQL + pgAdmin
docker compose ps                                        # wait for "healthy"
docker compose build ingestion                           # build the Python image
docker compose run --rm ingestion check                  # test source + database
docker compose run --rm ingestion                        # full pipeline
docker compose exec postgres psql -f /sql/verify_raw_load.sql
docker compose exec postgres psql -c "SELECT count(*) FROM staging.crashes_raw;"
docker compose run --rm ingestion profile                # profiling only
docker compose run --rm --entrypoint python ingestion -m pytest -q   # unit tests
Get-Content logs\ingestion.log -Tail 40                  # last log lines
docker compose down                                      # stop (data is kept)
```

## 21. Roadmap

| Phase | Deliverable |
|---|---|
| 1 | Proposal, architecture, schema, Docker environment ✔ |
| **2** | **Python ingestion into `staging`, raw landing files, run log, profiling ✔ ← this submission** |
| 3 | Kestra flows: daily ingestion, quality checks, transformation into `core` (see `flows/README.md`) |
| 4 | Dashboard on top of the `analytics` views |

## 22. Data licence and attribution

Data: City of Chicago, *Traffic Crashes – Crashes*, provided under the Terms of Use linked on the dataset page (https://data.cityofchicago.org/d/85ca-t3if). The data are provisional and may change as reports are amended.
