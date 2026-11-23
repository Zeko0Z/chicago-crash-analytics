# Phase 2 – Defense Guide (for every team member)

This guide helps each of us answer the professor and the TA alone.
Every topic has four parts:

- **Simple explanation** – the idea in easy words.
- **In our project** – a real example from our code.
- **TA question** – what they may ask.
- **Strong answer** – what you can say.

Tip: say the answer in your own words. Then show it: a file, a log line, or a SQL result. Showing is stronger than talking.

---

## 1. What is data ingestion?

**Simple explanation.** Ingestion means *bringing data in*. We take data from a source outside our system and put it inside our system. We do not change the data yet.

**In our project.** Our Python program downloads the Chicago crash data from the City website. It saves the file and puts the rows into PostgreSQL, in `staging.crashes_raw`.

**TA question.** "What does your ingestion do, step by step?"

**Strong answer.** "It has four steps. One: check that the source and the database are reachable. Two: extract, which means download the CSV file into `data/raw`. Three: load, which means copy all rows into `staging.crashes_raw` with PostgreSQL COPY. Four: profile, which means measure the quality of the raw data. Every step writes to the log, and every run is saved in `staging.ingestion_runs`."

---

## 2. How does the Python script get the data?

**Simple explanation.** Python sends an HTTP request to the City of Chicago website. The website answers with the data. Python writes the answer to a file, little by little.

**In our project.** `scripts/extract.py` uses the `requests` library with `stream=True`. It downloads 1 MB at a time and writes each piece to disk. So the full file (several hundred MB) is never in memory at once. In our test with 1.1 million rows, Python used only about 64 MB of RAM.

Before the download, we make two small API calls:
- the row count (`$select=count(*)`);
- the dataset metadata (the column list and the last update time).

**TA question.** "What happens if the internet stops in the middle of the download?"

**Strong answer.** "The download writes to a `.part` file first. If the connection breaks, the program waits and tries again: up to 3 attempts, and the wait grows each time (exponential back-off). The `.part` file only becomes a real landing file when the download is complete and every record has 49 fields. So a broken download can never be loaded."

---

## 3. Why did we choose the CSV export and not the JSON API?

**Simple explanation.** The City gives the data in two ways. One is a full CSV file. The other is a JSON API that returns small pages. We chose the CSV file.

**In our project.** URL: `https://data.cityofchicago.org/api/views/85ca-t3if/rows.csv?accessType=DOWNLOAD`

**TA question.** "The JSON API is more modern. Why not use it?"

**Strong answer.** "We had three reasons.
- One request gives the full snapshot. With JSON we need more than 1,100 pages of 1,000 rows, and the data changes every day, so rows can move between pages. Then we could miss rows or get the same row twice.
- The CSV is the publisher's own file, so we can keep it exactly as it is, byte for byte. The JSON API changes the data shape. It removes empty fields, it turns LOCATION into a nested object, it uses another date format, and it renames one column (`private_property_i`).
- PostgreSQL COPY reads CSV directly. It is the fastest way to load 1.1 million rows.

We still use the JSON API, but only for two small checks: the row count and the column list."

---

## 4. What is pagination?

**Simple explanation.** Pagination means getting big data in small pieces called pages. Example: rows 1–1000, then rows 1001–2000, and so on. You change a number (the *offset*) each time.

**In our project.** We do **not** need pagination, because the CSV export gives everything in one stream. With the JSON API it would look like this: `...85ca-t3if.json?$limit=1000&$offset=2000&$order=crash_record_id`.

**TA question.** "So where is pagination in your project?"

**Strong answer.** "We decided not to paginate, and we can explain why. Paging 1.1 million rows needs more than 1,100 requests. Because the dataset updates daily, a row can move from page 5 to page 6 while we read, and then we read it twice or miss one. One CSV stream is safer. If we used the API, we would always sort with `$order` so the pages stay stable, and we would stop when a page is empty."

---

## 5. What does "raw data" mean?

**Simple explanation.** Raw data is data *exactly as it came from the source*. No cleaning and no changes.

**In our project.** We keep raw data in two places:
1. the file `data/raw/crashes_<run_id>.csv` – identical to the download (we save a SHA-256 checksum to prove it);
2. the table `staging.crashes_raw` – the same values as text, plus `_source_file` and `_loaded_at`.

**TA question.** "Why do you keep raw data if you will clean it later?"

**Strong answer.** "If we find a bug in our cleaning in Phase 3, we can run the cleaning again from the raw data. We don't have to download again, and we never lose the original values. It also lets us prove where every value came from. This is called lineage."

---

## 6. Why is raw data stored as TEXT?

**Simple explanation.** TEXT can hold *any* value. A number column can hold "abc" by mistake. If the column type were INTEGER, PostgreSQL would reject that row and the load would stop.

**In our project.** All 49 source columns in `staging.crashes_raw` are TEXT. Example: dates stay as `"08/18/2023 12:50:00 PM"`. We convert them only in Phase 3.

**TA question.** "Is TEXT not bad for performance and storage?"

**Strong answer.** "For the final tables, yes. That is why `core.crashes` uses real types such as TIMESTAMP, SMALLINT and BOOLEAN. But the staging layer has a different job: accept everything and lose nothing. Bad values are found later by profiling, not rejected while loading."

---

## 7. Why must we NOT clean the data during raw ingestion?

**Simple explanation.** Cleaning means making decisions, for example "empty means No", or "delete this duplicate". Decisions can be wrong. If we clean during loading, the original value is gone forever.

**In our project.** Our loader does not trim spaces, cast types, remove duplicates or change labels. Our test proves it: we loaded a file with quotes, commas, line breaks, accents and spaces-only values. All 49 columns of all rows came back identical.

**TA question.** "You found a lane count of 1,191,625. Why didn't you fix it?"

**Strong answer.** "Because fixing it is a business rule, and business rules belong in Phase 3. Maybe the true value is 1, maybe it is unknown. We don't know yet. In Phase 2 we *measure* the problem: our profiler reports it as rule R07, with examples. In Phase 3 we will decide the rule, write it down, and apply it when we load `core`."

---

## 8. How does Python connect to PostgreSQL?

**Simple explanation.** Python uses a *driver*, a library that speaks the PostgreSQL protocol. We use **psycopg 3**. We give it the host, port, database, user and password.

**In our project.** `scripts/database.py`:
```python
psycopg.connect(host="postgres", port=5432, dbname=..., user=..., password=..., connect_timeout=10)
```
The values come from environment variables. Docker Compose reads them from `.env`. The password is never written in the code.

**TA question.** "What if PostgreSQL is not ready when Python starts?"

**Strong answer.** "Two protections. First, Docker Compose starts our container only when PostgreSQL is *healthy* (`depends_on: condition: service_healthy`). Second, Python tries to connect up to 5 times and waits longer each time. If the password is wrong, it stops at once with a clear message, because trying again cannot help."

---

## 9. What does the Dockerfile do?

**Simple explanation.** A Dockerfile is a *recipe* to build an image. An image is a small computer system with everything our program needs.

**In our project.** Our `Dockerfile`:
1. starts from `python:3.12-slim` (official Python);
2. installs `scripts/requirements.txt` (requests, psycopg, python-dotenv);
3. copies our code (`scripts/`, `sql/`, `tests/`);
4. creates a normal user (not root) for safety;
5. sets the start command: `python -m scripts.main run`.

**TA question.** "Why do you copy requirements.txt before the code?"

**Strong answer.** "Docker caches every step. The libraries change rarely, the code changes often. If requirements.txt did not change, Docker reuses the cached install step, so building after a code change takes seconds, not minutes."

---

## 10. What does docker-compose.yml do?

**Simple explanation.** Compose starts *several containers together*, with their settings, networks and volumes, from one file.

**In our project.** Three services:
- `postgres` – the database (Phase 1);
- `pgadmin` – the web interface (Phase 1);
- `ingestion` – our Python pipeline (Phase 2), built from our Dockerfile.

`ingestion` has `profiles: ["ingestion"]`. So `docker compose up -d` starts only the database and pgAdmin, like in Phase 1. We run the pipeline when we want, with `docker compose run --rm ingestion`.

**TA question.** "Why is ingestion not started with `docker compose up`?"

**Strong answer.** "Because it is a *job*, not a server. It runs, finishes and exits. We don't want a big download every time someone starts the database. `docker compose run --rm ingestion` starts it on demand, shows the logs live, and removes the container at the end. In Phase 3, Kestra will start it on a schedule."

---

## 11. What is Docker networking?

**Simple explanation.** Containers are separate. A Docker network connects them, like a small private LAN. On this network, every container can find the others **by service name**.

**In our project.** All three services are on the network `crashes_net`. The ingestion container reaches the database with the name `postgres`.

**TA question.** "How does the ingestion container find the database IP address?"

**Strong answer.** "Docker has an internal DNS. The name `postgres` (our service name) is translated to the container's IP on `crashes_net`. We never write an IP address, because it can change every time the container restarts."

---

## 12. Why `postgres` and not `localhost` inside Docker?

**Simple explanation.** `localhost` means "this same machine". Inside a container, "this machine" is the container itself.

**In our project.** In the ingestion container, `localhost:5432` would look for PostgreSQL *inside the Python container*, and there is none. So in `docker-compose.yml` we set `DB_HOST: postgres` and `DB_PORT: "5432"`. On our laptop (outside Docker) we use `localhost` and the published port from `.env` (`POSTGRES_PORT`).

**TA question.** "If I change POSTGRES_PORT to 5433, does the pipeline need a change?"

**Strong answer.** "No. POSTGRES_PORT is only the port *published on the laptop*. Inside the Docker network, PostgreSQL always listens on 5432. That is why the ingestion service uses `DB_PORT: 5432`, not POSTGRES_PORT."

---

## 13. What do volumes do?

**Simple explanation.** A container's own disk is deleted when the container is removed. A volume is storage *outside* the container, so the data survives.

**In our project.**
- Named volume `crashes_postgres_data` holds the database files. `docker compose down` keeps it. Only `docker compose down -v` deletes it.
- Bind mounts for the ingestion container: `./data/raw` (landing files), `./logs` (log files) and `./docs` (profiling report). So we can open these files on our laptop after the container exits.

**TA question.** "You ran `docker compose down`. Is the crash data gone?"

**Strong answer.** "No. The rows are in the named volume `crashes_postgres_data`, which `down` does not delete. After `docker compose up -d`, the same 1.1 million rows are still there. Only `down -v` removes the volume."

---

## 14. What is execution logging?

**Simple explanation.** Logging means the program writes what it is doing, with the time, while it runs. Later we can see what happened, and why it failed.

**In our project.** We log in four places:
- the screen (live);
- `logs/ingestion.log` (with error details);
- `logs/runs.jsonl` (one line per run);
- the table `staging.ingestion_runs`.

At the end, a **PIPELINE SUMMARY** shows: run ID, status, start and end time, duration, source URL, source status, records fetched, rows loaded, database status, and the error if there is one.

**TA question.** "How do you know how many rows were loaded yesterday?"

**Strong answer.** "We query `staging.ingestion_runs`. It has one row per run with `records_fetched`, `rows_loaded`, `status` and `duration_seconds`. Command: `docker compose exec postgres psql -f /sql/verify_raw_load.sql`."

---

## 15. What is data profiling?

**Simple explanation.** Profiling means *measuring* the data to learn its quality. How many values are empty? Are there duplicates? Are there impossible values? We measure. We do not change.

**In our project.** `scripts/profiling.py` runs only SELECT queries on `staging.crashes_raw`. It checks missing values, duplicates, wrong labels, wrong types, impossible dates, out-of-range numbers and inconsistent columns: 25 rules. It writes `docs/profiling_report.md`.

Examples from the real source (API, 21 Nov 2026):
- `lane_cnt` is 82 % empty, and its maximum is 1,191,625;
- 75 crashes have latitude 0;
- 39.6 % of primary causes are "UNABLE TO DETERMINE".

**TA question.** "How do you know your profiling numbers are correct?"

**Strong answer.** "We tested the profiler with a test file where *we* planted exact problems: 3 duplicate rows, 2 impossible dates, 2 lane counts above 12, and so on. The profiler found exactly the planted numbers, 24 out of 24, and no false alarms. We also compare with counts from the City API."

---

## 16. Raw (staging), core and analytics: what is the difference?

**Simple explanation.** Three layers, like a kitchen:
- **staging** = the shopping bags, exactly as bought;
- **core** = washed and cut ingredients, clean and organised;
- **analytics** = the meal on the plate, ready to eat.

**In our project.**
- `staging.crashes_raw`: 49 TEXT columns, unchanged values (Phase 2 fills it).
- `core.crashes` + 6 lookup tables: real types, foreign keys, CHECK constraints (Phase 3 fills it).
- `analytics` views: answers to our 3 questions (Q1 day×hour, Q2 causes, Q3 weather/light).

**TA question.** "Why not load the CSV directly into core?"

**Strong answer.** "Core has strict types and constraints. One bad value, like hour 24 or the text 'abc' in a number column, would stop the whole load. Staging accepts everything. Then we measure the problems, and in Phase 3 we clean with clear rules. Also, if a cleaning rule is wrong, we fix it and rebuild core from staging, without downloading again."

---

## 17. What happens when the pipeline fails?

**Simple explanation.** A good pipeline fails *safely*. The old data stays correct, and the failure is visible.

**In our project.**
- **Download fails:** retry up to 3 times. If it still fails, the database is not touched.
- **Load fails in the middle:** `TRUNCATE` and `COPY` are in **one transaction**, so PostgreSQL does a ROLLBACK. The old snapshot comes back, complete. (We tested this with a bad row at position 18,000: after the error, the old 20,005 rows were still there.)
- **Partial export:** if the new file has less than 90 % of the current rows, the load is refused.
- **Two loads at once:** an advisory lock lets only one run.
- **Always:** the error is logged, the run is saved as FAILED, and the exit code is 1.

**TA question.** "If the server crashes during COPY, do we lose the data?"

**Strong answer.** "No. Nobody can see a half-loaded table. TRUNCATE locks the table, so other sessions wait until our COMMIT or ROLLBACK. If the server crashes before COMMIT, PostgreSQL recovers from its write-ahead log (WAL), and the unfinished transaction is simply not applied. The old data is still there. On the next run, the pipeline marks the interrupted run as FAILED in `ingestion_runs`."

---

## 18. How can we verify that the records were really inserted?

**Simple explanation.** Don't trust the log alone. Ask the database.

**In our project.** Three ways:
1. `docker compose exec postgres psql -c "SELECT count(*) FROM staging.crashes_raw;"`
2. `docker compose exec postgres psql -f /sql/verify_raw_load.sql`. It shows the row count, the source file and load time, the last runs, and a reconciliation (difference must be 0).
3. In pgAdmin: Servers → Chicago Crashes (Docker) → chicago_crashes → Schemas → staging → Tables → crashes_raw → right click → View/Edit Data → First 100 Rows.

The pipeline itself checks three numbers before COMMIT: records in the file = rows sent = rows in the table. If they differ, it rolls back.

**TA question.** "Show me that the values were not changed."

**Strong answer.** "Look at `crash_date`. It is still text like `08/18/2023 12:50:00 PM`, the source format, not a converted timestamp. All 49 source columns are TEXT (query 4 in verify_raw_load.sql). And the landing file's SHA-256 checksum is saved in `ingestion_runs`, so we can prove which exact file was loaded."

---

## Extra short questions

| Question | Short answer |
|---|---|
| What is idempotent? | Running it again gives the same result. Our re-run replaces the snapshot, so there are no duplicates. |
| Full refresh or incremental? | Full refresh: simple and always equal to the source. Cost: we download about 1.1 M rows each time. |
| What is COPY? | PostgreSQL's bulk-load command. It is much faster than 1.1 million INSERT statements. |
| What is a transaction? | A group of steps that succeed together or fail together (COMMIT or ROLLBACK). |
| Why not pandas? | We don't need a DataFrame to copy text. Loading 1.1 M × 49 values into pandas costs GBs of RAM; the csv module streams with about 64 MB. |
| What is SHA-256? | A fingerprint of a file. If one byte changes, the fingerprint changes. |
| What if Chicago adds a new column? | The header check stops the run with a clear message: "schema drift". We add the column to the table and to `columns.py`. |
| Why `.env` and `.env.example`? | `.env` has real passwords and is never in Git. `.env.example` is the template without secrets. |
| Why UTC in the logs? | One clear time zone; it matches `_loaded_at`. |
| What is an exit code? | 0 = success, 1 = failure. Kestra (Phase 3) uses it to decide the next step. |
| What is the advisory lock? | A named lock in PostgreSQL, so only one load can run at a time. |
| Where are the raw files? | `data/raw/` (not in Git, because they are too big). The newest 3 are kept (`RAW_KEEP_FILES`). |

---

## Live demo script (about 5 minutes)

Use **PowerShell** in the project folder. Before the lab: run the full pipeline once at home (the download can take several minutes), so the data is already loaded.

```powershell
# 1. Containers and health
docker compose up -d
docker compose ps                       # postgres = healthy

# 2. Connection test (source + database), fast
docker compose run --rm ingestion check

# 3. Full pipeline (if the lab internet is fast) ...
docker compose run --rm ingestion
#    ... or, without internet: load the file we already downloaded
docker compose run --rm ingestion load

# 4. Prove the rows are in the database
docker compose exec postgres psql -f /sql/verify_raw_load.sql

# 5. Show re-run safety: run again, the count stays the same
docker compose run --rm ingestion load --skip-profile
docker compose exec postgres psql -c "SELECT count(*) FROM staging.crashes_raw;"

# 6. Show the profiling report
notepad docs\profiling_report.md
```

What to say at each step:
1. "The database is healthy, so ingestion is allowed to start."
2. "The source and the database are reachable, and the CSV header matches our 49 columns."
3. Point at the log lines: download → validation → COPY → COMMIT → PIPELINE SUMMARY.
4. "Records fetched = rows loaded = rows in the table. The difference is 0."
5. "Same count after a re-run: no duplicates, because of the full refresh in one transaction."
6. "These are the quality problems Phase 3 will fix."
