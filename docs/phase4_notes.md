# Phase 4 – Workflow Orchestration & Automation with Kestra: Technical Notes

**Project:** Chicago Traffic Crash Analytics · **Builds on:** Phase 1 (schema, Docker), Phase 2 (raw ingestion), Phase 3 (cleaning, star schema, quality gates)
**Kestra:** open-source edition `kestra/kestra:v2.0.13` (pinned) · **Flow:** `chicago.crashes / main_pipeline` in [`flows/main_pipeline.yaml`](../flows/main_pipeline.yaml)

> **Verification status (read before the lab).** The Phase 4 code, the flow logic and the idempotency
> were tested in the development sandbox against a real PostgreSQL 16 database with synthetic data
> (§12, logs in [`test_logs/phase4/`](test_logs/phase4/README.md)). **Kestra itself and the Docker
> images were not run there**: the sandbox cannot download Docker images. The first `docker compose up -d --build`
> on a team laptop is the first real Kestra test. Do it before the lab and take the screenshots listed in §12.

---

## 1. Phase 4 objective

Phases 2 and 3 already had one command per step, but a person had to start each one in the right
order. Phase 4 hands that job to **Kestra**, a workflow orchestrator:

- run the pipeline **in a strict order**: Ingestion → Cleaning → PostgreSQL Loading → SQL Quality Checks;
- start a step **only if the previous one succeeded**, and stop at the first failure;
- run it **on a schedule** (daily) or **manually** from a web UI;
- keep **logs and a visual topology** of every execution, so a failed step is easy to find;
- be **idempotent**: running the flow again on the same data must never duplicate rows.

What did **not** change: the cleaning rules, the SQL, the schema, the views and the quality checks.
Kestra calls the existing commands; it contains no business logic of its own.

## 2. Kestra architecture and its role in the project

```mermaid
flowchart LR
    portal["Chicago Data Portal<br/>CSV export + JSON API"]
    subgraph compose["Docker Compose project chicago-crashes · network crashes_net"]
        subgraph kestra["kestra container (server standalone)"]
            ui["Web UI + API :8080"]
            sch["Scheduler<br/>cron 0 3 * * * Africa/Cairo"]
            exe["Executor"]
            wrk["Worker - Process task runner<br/>python -m scripts.main &lt;command&gt;"]
        end
        kpg[("kestra_postgres<br/>flows, executions, logs, queue")]
        pg[("postgres<br/>staging · core · analytics")]
        pga["pgAdmin"]
    end
    files["bind mounts<br/>./flows ./scripts ./sql (ro)<br/>./data ./logs ./docs"]
    portal -->|1 ingestion| wrk
    sch --> exe --> wrk
    ui --> exe
    exe <--> kpg
    wrk -->|2 clean / 3 load / 4 quality / 5 counts<br/>host postgres:5432| pg
    pga --> pg
    files --- kestra
```

Inside the one `kestra` container (`server standalone`), four Kestra components run together:

| Component | Job in this project |
|---|---|
| Web UI + API | Shows the flow, starts manual executions, shows the topology, logs, outputs. Login with `KESTRA_ADMIN_EMAIL` / `KESTRA_ADMIN_PASSWORD`. |
| Scheduler | Fires the `daily_schedule` trigger (03:00 Cairo). |
| Executor | Decides the next task: the next one in the list if the last one succeeded, the `errors` branch if it failed. |
| Worker | Runs each task. Our tasks use the **Process task runner**: a child process inside the Kestra container runs `python -m scripts.main <command>`. |

Kestra keeps its own state (flow revisions, executions, logs, the queue) in **its own database**,
`kestra_postgres`. It never mixes with the crash data in `postgres`, and resetting one does not touch the other.

End-to-end data path:

```
Chicago Data Portal → Kestra task ingestion (Python, Phase 2) → PostgreSQL staging.crashes_raw
→ Kestra task cleaning (Python, Phase 3 steps 1-3, Gate 1) → data/clean/*.csv + handoff_latest.json
→ Kestra task postgres_loading (Phase 3 steps 4-6: core star schema, Gate 2 before COMMIT, analytics report)
→ Kestra task sql_quality_checks (sql/quality_checks.sql on committed data)
→ Kestra task row_counts (sql/idempotency_check.sql) → analytics views answer Q1-Q3
```

## 3. Docker Compose integration

Two services were added to the **existing** `docker-compose.yml`. Nothing was removed or renamed.

| Service | Image | Starts with `up -d`? | Purpose |
|---|---|---|---|
| `postgres` | `postgres:16-alpine` | yes | project database (unchanged) |
| `pgadmin` | `dpage/pgadmin4:9` | yes | database UI (unchanged) |
| `ingestion` | `chicago-crashes-pipeline:latest` | no (profile) | manual Phase 2 job (unchanged; env moved to a shared anchor) |
| `transform` | `chicago-crashes-pipeline:latest` | no (profile) | manual Phase 3 job (unchanged; env moved to a shared anchor) |
| **`kestra_postgres`** | `postgres:16-alpine` | yes | Kestra's metadata database (volume `crashes_kestra_postgres_data`) |
| **`kestra`** | built from [`Dockerfile.kestra`](../Dockerfile.kestra) → `chicago-crashes-kestra:v2.0.13` | yes | Kestra server + UI on `127.0.0.1:${KESTRA_PORT:-8080}` |

Key settings of the `kestra` service:

| Setting | Value | Why |
|---|---|---|
| Network | `crashes_net` (the existing one) | the tasks reach the database at host `postgres`, port `5432`, like the other jobs |
| `depends_on` | `postgres` and `kestra_postgres` **healthy** | Kestra starts only when both databases accept connections |
| Environment | `<<: [*pipeline-env, *ingestion-env, *transform-env]` | the **same** variables as the `ingestion` and `transform` jobs (shared YAML anchors), so the tasks behave exactly like the manual commands |
| `KESTRA_CONFIGURATION` | datasource `kestra_postgres`, basic-auth from `.env`, local storage, `micronaut.io.watch` on `/app/flows`, `recoverMissedSchedules: NONE` | Kestra's own configuration, adapted from the official Docker Compose file |
| Volumes | `kestra_data:/app/storage` (named), `./flows:/app/flows`, `./scripts` + `./sql` **read-only** at `/opt/chicago`, `./data/raw`, `./data/clean`, `./logs`, `./docs` | Kestra runs the repository's code unchanged and writes to the same folders as the manual jobs |
| Ports | `127.0.0.1:8080:8080` | UI only reachable from this computer (management port 8081 not published) |
| User | `kestra` (uid 1000, from the image) | not root; the same uid as the pipeline image's `appuser` |
| `restart` / `stop_grace_period` | `unless-stopped` / `6m` | official values: running tasks get time to finish when Kestra stops |

**Why a small custom image?** The official image already contains Python 3.12. `Dockerfile.kestra` adds only
a separate virtual environment `/opt/pipeline-venv` with `scripts/requirements.txt` (requests, psycopg 3,
python-dotenv). The code itself is mounted, not copied, so a change in `scripts/` needs no rebuild.

**Why the Process task runner and not the Docker task runner?** The Docker runner would start the pipeline image
as a sibling container. That needs the Docker socket inside Kestra (root access to the host's Docker) and
**absolute host paths** for the data folders, which differ on every laptop (`C:\Users\...` on Windows).
The Process runner needs neither: the relative bind mounts in `docker-compose.yml` work the same on Windows,
macOS and Linux. Trade-off: the tasks share the Kestra container's CPU and memory (documented by Kestra as
"no isolation"), which is fine for one flow on one laptop.

**Secrets.** The flow files contain no credentials. Passwords live only in `.env` (ignored by Git), reach the
container as environment variables, and the Process runner passes the container environment to the scripts.
`.env.example` has placeholders only. Four new variables are required (Compose stops with a clear message if one is missing):
`KESTRA_DB_PASSWORD`, `KESTRA_ADMIN_EMAIL`, `KESTRA_ADMIN_PASSWORD` (≥ 8 characters, an upper-case letter and a digit), and optionally `KESTRA_PORT`, `KESTRA_DB_USER`.

## 4. Workflow structure and task sequence

[`flows/main_pipeline.yaml`](../flows/main_pipeline.yaml) — namespace `chicago.crashes`, id `main_pipeline`:

| # | Task id | Command (inside Kestra) | Phase | Writes | Fails with |
|---|---|---|---|---|---|
| 1 | `ingestion` | `run` (download) or `load` (reuse_last_file) | 2 | `data/raw/*.csv`, `staging.crashes_raw` (TRUNCATE + COPY, 1 transaction), profiling report | exit 1 (source/DB error; previous snapshot intact) |
| 2 | `cleaning` | `clean` | 3 steps 1-3 | `data/clean/crashes_clean_<run>.csv`, `…rejected…csv`, `handoff_latest.json`, row in `staging.cleaning_runs` | exit 2 (Gate 1, nothing written to core) / 1 |
| 3 | `postgres_loading` | `load-core` | 3 steps 4-6 | dimensions + `core.crashes` + rejected rows + quality results in **one transaction**, cleaning + analytics reports | exit 3 (Gate 2 → ROLLBACK) / 1 (hand-off check) |
| 4 | `sql_quality_checks` | `quality` | 3 | `staging.quality_check_results`, `docs/quality_report_manual.md` | exit 3 (mandatory check FAIL) |
| 5 | `row_counts` | `counts` | 4 | nothing (read-only), counts as Kestra outputs | exit 1 if a "must be 0" check is not 0 |

Every task is an `io.kestra.plugin.scripts.shell.Commands` task with `taskRunner: io.kestra.plugin.core.runner.Process`,
one command line `cd /opt/chicago && /opt/pipeline-venv/bin/python -m scripts.main <command>` (from `variables.pipeline`),
a `description`, and a `timeout` (2 h for ingestion, 10-30 min for the others).

**Sequence.** Kestra runs the `tasks` list top to bottom. A task starts only after the previous task is SUCCESS;
a non-zero exit code makes the task FAILED, Kestra skips every later task and runs the `errors` branch.

**Why the transform was split.** The assignment asks for Cleaning and PostgreSQL Loading as separate, visible steps.
Phase 3 had one command (`transform`) doing both. Phase 4 adds two commands that call **the same functions**
(`_clean_and_validate()` and `_load_and_report()` in `scripts/transformation.py`); `transform` still works as before.
The `cleaning` task leaves a hand-off file; `postgres_loading` loads only if:

- the run exists and is not already loaded (status ≠ SUCCESS),
- the clean and rejected files still have the SHA-256 recorded at cleaning time,
- `staging.crashes_raw` is still the snapshot that was cleaned (row count, source file and `_loaded_at` unchanged).

Otherwise it stops with a clear message and changes nothing (tested, §12).

**Other flow settings**

| Setting | Value | Effect |
|---|---|---|
| `inputs.ingestion_mode` | `download` (default) / `reuse_last_file` | `reuse_last_file` reloads the newest file in `data/raw` — no internet needed, same data for the idempotency demo |
| `concurrency` | `limit: 1`, `behavior: QUEUE` | a scheduled and a manual execution never overlap; the second waits. The scripts also hold a PostgreSQL advisory lock. |
| `errors` | `report_failed_task` (Log, level ERROR) | prints which task failed: `{{ tasksWithState('FAILED')[0]['taskId'] }}` |
| `outputFiles` | profiling, cleaning, analytics and quality reports | the report files can be opened in each task's **Outputs** tab |
| `labels` | `project`, `phase` | filter executions in the UI |

[`flows/main_failure_demo.yaml`](../flows/main_failure_demo.yaml) (`failure_demo`) is the safe failure demonstration (§10).

## 5. How Kestra connects to PostgreSQL and to the Python scripts

- **Python:** the Process runner starts `/opt/pipeline-venv/bin/python -m scripts.main <command>` in `/opt/chicago`,
  where `./scripts` and `./sql` are mounted read-only. `PROJECT_ROOT` resolves to `/opt/chicago`, so the scripts find
  `sql/…` and write to `data/`, `logs/` and `docs/` exactly as in the `transform` container.
- **PostgreSQL (project data):** the scripts read `DB_HOST=postgres`, `DB_PORT=5432`, `POSTGRES_USER/PASSWORD/DB` from the
  environment (the same anchor as the other jobs) and connect with psycopg 3 over the Docker network `crashes_net`.
  Inside Docker the host is the **service name** `postgres`, never `localhost`.
- **PostgreSQL (Kestra metadata):** Kestra itself connects by JDBC to `jdbc:postgresql://kestra_postgres:5432/kestra`.
- **Exit codes → task state:** 0 = SUCCESS; 1 = error; 2 = Gate 1 failed; 3 = quality check failed. Any non-zero → FAILED.
- **Logs:** normal lines go to stdout (INFO in Kestra); `ERROR` lines go to stderr (ERROR in Kestra, shown in red).
  `scripts/logger.py` was changed for this. The same lines are still written to `logs/ingestion.log`.

## 6. Scheduling and cron configuration

```yaml
triggers:
  - id: daily_schedule
    type: io.kestra.plugin.core.trigger.Schedule
    cron: "0 3 * * *"          # minute hour day-of-month month day-of-week
    timezone: Africa/Cairo      # 03:00 Cairo time, every day
    recoverMissedSchedules: NONE
    inputs:
      ingestion_mode: download
```

- **Why daily at 03:00:** the City updates the dataset every day; 03:00 Cairo is outside lab and working hours.
- **Timezone:** written explicitly. Without it Kestra uses the server's zone (UTC in the container).
- **Missed runs:** a laptop that was off at 03:00 does **not** start a 1 M-row run when Kestra starts again
  (`recoverMissedSchedules: NONE`, also set globally in `KESTRA_CONFIGURATION`). Use **Backfill** in the Triggers tab to replay a window on purpose.
- **Change it:** edit `cron`, e.g. `"0 */6 * * *"` (every 6 hours), `"30 2 * * 1-5"` (02:30 on weekdays), or `"@daily"`.
- **Disable it:** add `disabled: true` under the trigger, or switch it off in the flow's **Triggers** tab. Manual runs still work.
- **Manual runs:** always possible, independent of the trigger (§8).

## 7. Idempotency strategy

Re-running the flow on the same data must give exactly the same tables. Each layer already had a safe loading
strategy; Phase 4 keeps them and adds the proof.

| Layer | Strategy | Where | Result of a re-run |
|---|---|---|---|
| `staging.crashes_raw` | full refresh: `TRUNCATE` + `COPY` in **one transaction**; guard against a much smaller file | `scripts/load_staging.py` | same rows, never appended |
| dimensions (6 tables) | `INSERT … ON CONFLICT (name) DO NOTHING` + `UNIQUE` labels | `sql/transformations.sql` | no duplicate labels, ids stay stable |
| `core.crashes` | `TRUNCATE` + `INSERT … LEFT JOIN` dimensions, **same transaction** as Gate 2; PRIMARY KEY `crash_record_id` | `sql/transformations.sql`, `scripts/load_core.py` | same rows; a failed check rolls back to the previous rows |
| `staging.crashes_rejected` | keyed by `(run_id, raw_row_number)`; written in the load transaction | `scripts/load_core.py` | one set per run (audit) |
| `staging.ingestion_runs`, `cleaning_runs`, `quality_check_results` | one row per run | — | **+1 per run, by design** (audit trail) |
| Kestra flow | `concurrency.limit: 1` + PostgreSQL advisory lock | flow file, `scripts/database.py` | two runs never write at the same time |

A failed run never leaves a half-loaded table, because every write that changes data is inside a single
transaction (`TRUNCATE` is transactional in PostgreSQL). The split tasks add the hand-off checks of §4.

**Proof query** — [`sql/idempotency_check.sql`](../sql/idempotency_check.sql) (read-only, one statement). Run it before and after each execution:

```bash
docker compose exec postgres psql -f /sql/idempotency_check.sql
```

It lists the rows of every layer and three "must be 0" checks (duplicate `crash_record_id`, orphan foreign keys,
duplicate dimension labels). The `row_counts` task runs the same file and shows the numbers in its **Outputs** tab.
Direct checks:

```sql
SELECT count(*) AS rows, count(DISTINCT crash_record_id) AS distinct_ids FROM core.crashes;   -- must be equal
SELECT crash_record_id, count(*) FROM core.crashes GROUP BY 1 HAVING count(*) > 1;             -- must be empty
SELECT count(*), count(DISTINCT _source_file) FROM staging.crashes_raw;                        -- 1 snapshot only
SELECT run_id, status, raw_rows, clean_rows, rejected_rows FROM staging.cleaning_runs ORDER BY started_at;
```

Note: in the real data `staging.crashes_raw` may contain more rows than distinct ids **if the City's export itself
has duplicates** — the raw layer keeps the source untouched and cleaning rules C03/C04 remove them. What matters for
idempotency is that the count does not grow between runs.

## 8. How to run the workflow manually

1. `docker compose up -d --build` (the first time it downloads the Kestra image, which is large, and builds `chicago-crashes-kestra`). Wait until `docker compose ps` shows `postgres` and `kestra_postgres` healthy and `kestra` running; the UI can take a minute to answer after the container starts (`docker compose logs -f kestra` shows when the server is up).
2. Open **http://localhost:8080** and log in with `KESTRA_ADMIN_EMAIL` / `KESTRA_ADMIN_PASSWORD` from `.env`.
3. **Flows** → namespace `chicago.crashes` → **`main_pipeline`**. (If it is missing, see §10.)
4. Click **Execute** (top right), choose `ingestion_mode` (`download` the first time; `reuse_last_file` for fast re-runs), then **Execute** again.
5. Kestra opens the execution page: **Gantt** / **Topology** / **Logs** / **Outputs** tabs.

The whole flow on the full 1.1 M rows takes several minutes (download time depends on the network). For the lab,
run it once with `download` beforehand, then use `reuse_last_file` live.

Without the UI, the same steps still exist as manual commands (unchanged Phase 2/3 usage, plus the new ones):

```bash
docker compose run --rm ingestion                 # = task ingestion (download)
docker compose run --rm transform clean           # = task cleaning
docker compose run --rm transform load-core       # = task postgres_loading
docker compose run --rm transform quality         # = task sql_quality_checks
docker compose run --rm transform counts          # = task row_counts
docker compose run --rm transform                 # Phase 3 in one step (cleaning + loading together)
```

## 9. Monitoring: execution logs and topology

| Where | What you see |
|---|---|
| **Executions** list (left menu) | every execution with state (SUCCESS green, FAILED red, RUNNING, QUEUED), duration, trigger (manual / schedule), labels; filter by namespace, flow, state, date |
| Execution → **Topology** | the five tasks as connected boxes, left to right, each coloured by its state — the dependency chain is visible |
| Execution → **Gantt** | one bar per task with start time and duration; a failed bar is red |
| Execution → **Logs** | the scripts' own log lines per task; filter by level (ERROR) or by task; the summary block at the end of each task (`PIPELINE SUMMARY` / `PHASE 3 SUMMARY`) |
| Execution → **Outputs** | `row_counts` → the counts; report files of `ingestion`, `postgres_loading`, `sql_quality_checks` (preview / download) |
| Flow → **Triggers** | the schedule, next run date, enable/disable, Backfill |
| Terminal | `docker compose logs -f kestra` (Kestra server log), `logs/ingestion.log`, `logs/runs.jsonl` (one JSON line per script run) |
| Database | `staging.ingestion_runs`, `staging.cleaning_runs` (status, failed_step, error_message), `staging.quality_check_results` |

## 10. Error handling and debugging

**What happens when a task fails**

1. The script logs the reason (`FAILED: …`, `PIPELINE HALTED …`, `FAILED RULE <id> - <rule>`) and exits with 1, 2 or 3.
2. Kestra marks the task **FAILED** (red in Topology and Gantt), does not start the next tasks, and marks the execution FAILED.
3. The `errors` branch runs `report_failed_task`: an ERROR log line naming the failed task id.
4. The database keeps its last good data: each load is a single transaction, Gate 2 rolls back, and the run is
   recorded as `FAILED` with `failed_step` and `error_message` in `staging.cleaning_runs` / `ingestion_runs`.

**How to debug a failed task (step by step)**

1. Executions → open the red execution → **Topology**: the red box is the failed task.
2. Click it → **Logs**, or the Logs tab filtered on **ERROR**: read `FAILED`, `PIPELINE HALTED` and `FAILED RULE` lines.
3. Read the exit code at the end of the task log and match it:

| Exit code | Meaning | Typical cause | Fix |
|---|---|---|---|
| 1 | error | database down, source unreachable, hand-off changed, wrong `.env` | read the message; `docker compose ps`; check the network / `.env` |
| 2 | Gate 1 failed (cleaning task) | the new raw snapshot has an unexpected format | look at the `[FAIL] Pnn` line; nothing was loaded |
| 3 | quality check failed (loading or quality task) | a mandatory rule failed | look at `FAILED RULE`; `docs/quality_report_failed.md`; core kept its previous data |

4. More detail: `logs/ingestion.log` (DEBUG level and full tracebacks), `SELECT * FROM staging.cleaning_runs ORDER BY started_at DESC LIMIT 5;`.
5. Recover: fix the cause, then either **Restart** the failed execution (Kestra re-runs from the failed task) or
   **Execute** the flow again. Re-running is always safe (§7). Note: after a failed `postgres_loading`, a restart of that
   task alone is accepted; if the raw table changed in between, the hand-off check asks for a new cleaning run — run the whole flow again.

**Safe failure demonstration — flow `failure_demo`**

It runs the Phase 3 bad-data test (Scenario B): planted duplicate key, negative count and orphan foreign key in
**isolated copies** (schema `qa_test`, a 200-row file copy), never in `staging.crashes_raw` or `core`.
Expected result: task `quality_gate_with_planted_bad_data` FAILED with exit code 3 and the lines
`FAILED RULE FK01 / NR01 / PK01 / RC02`; task `never_runs_after_a_failure` is not run; the error branch logs the
failed task and runs the row counts again (they equal the counts before). Run `main_pipeline` once before it,
because the test copies the latest clean file. Recovery: execute `main_pipeline` again → green.

**If a flow does not appear in the UI**

- The file name must start with `main_` (Kestra's local flow sync reads the tenant from the file name; the open-source tenant is `main`).
- `docker compose logs kestra | grep -i "flow"` shows parsing errors; an invalid flow is ignored.
- After editing a file on Windows/macOS: `docker compose restart kestra` (file-change events may not reach the container).
- Fallback: Flows → **Create** → paste the YAML of the file → Save.

## 11. Reproduce the environment on another machine

Requirements: Docker Desktop (Compose v2.24+), about **4 GB of free memory for Docker** (Kestra is a Java server), ports 5432, 5050 and 8080 free (or change them in `.env`).

```bash
git clone https://github.com/Zeko0Z/chicago-crash-analytics.git
cd chicago-crash-analytics
cp .env.example .env            # Windows: copy .env.example .env  - then set every password
docker compose up -d --build    # postgres, pgadmin, kestra_postgres, kestra
docker compose ps               # postgres + kestra_postgres "healthy", kestra "running"
# open http://localhost:8080 -> chicago.crashes -> main_pipeline -> Execute
```

Coming from Phase 3 with an existing `.env`: add the five `KESTRA_*` lines from `.env.example` first, otherwise
Compose stops with `Set KESTRA_DB_PASSWORD in .env`. The project database volume is kept; nothing has to be re-loaded.

Everything Kestra needs is in Git: `docker-compose.yml`, `Dockerfile.kestra`, `flows/*.yaml`, `scripts/`, `sql/`.
Kestra's own state (execution history) lives in the volumes `crashes_kestra_postgres_data` and `crashes_kestra_data`;
`docker compose down` keeps them, `docker compose down -v` deletes them **and the crash data**.

## 12. Testing and verification

Logs: [`test_logs/phase4/`](test_logs/phase4/README.md). Environment: development sandbox, 29 Nov 2026, real PostgreSQL 16.15,
synthetic source of 20,001 records in the real export format. The flow files were executed by a small sequential lab runner
that follows them task by task (it is **not** Kestra; see the logs README).

| Test | Expected | Actual | Status |
|---|---|---|---|
| Unit tests (85 existing + 15 Phase 4) | all pass | 100 passed | ✅ PASS |
| `docker compose config` with `.env.example` | valid; 4 services by default, + ingestion/transform with profiles | valid; services as expected | ✅ PASS |
| `KESTRA_CONFIGURATION` after Compose interpolation | valid YAML | parses: `datasources`, `kestra`, `micronaut` | ✅ PASS |
| Flow YAML structure | 5 tasks in order, existing CLI commands, Process runner, timeouts, schedule with timezone, no credentials | checked by `tests/test_phase4.py` | ✅ PASS |
| Execution 1 (download) on a fresh database | 5 tasks SUCCESS | SUCCESS; raw 20,001, core 20,000, 40/40 Gate 2 checks | ✅ PASS (lab runner) |
| Execution 2 (same data) | identical counts, 0 duplicates | identical; only the run-log tables +1 | ✅ PASS (lab runner) |
| Execution 3 (reuse_last_file) | identical counts | identical | ✅ PASS (lab runner) |
| Duplicate keys after 3 runs | 0 | `count(*)` = `count(DISTINCT)` = 20,000; `HAVING count(*) > 1` empty | ✅ PASS |
| `failure_demo` | task 2 FAILED (exit 3), task 3 not run, error branch logs the task id, data unchanged | as expected; counts before = after | ✅ PASS (lab runner) |
| Recovery after the failure | main_pipeline SUCCESS | SUCCESS | ✅ PASS (lab runner) |
| `load-core` twice for one cleaning run | refused, data unchanged | exit 1 "already loaded" | ✅ PASS |
| Raw table re-loaded between cleaning and loading | refused | exit 1 "staging.crashes_raw changed after cleaning"; run FAILED | ✅ PASS |
| Clean file modified between the tasks | refused | exit 1 "SHA-256 differs"; run FAILED | ✅ PASS |
| Bad value reaches the load | Gate 2 FAIL → ROLLBACK | exit 3, FK09, core unchanged | ✅ PASS |
| Regression: `check`, `transform`, `quality`, `bad-data-test` | 0, 0, 0, 3 | 0, 0, 0, 3 | ✅ PASS |
| `docker compose build kestra` / `up` | image builds, containers start | **not run** – Docker Hub blocked in the sandbox | ⚠️ NOT VERIFIED |
| Kestra UI, flow registration by file watch, topology, real Kestra logs | flow listed, green topology | **not run** – see above | ⚠️ NOT VERIFIED |
| Full real dataset (1.1 M rows) through the flow | same counts as Phase 3 | **not run** – no internet access to the portal | ⚠️ NOT VERIFIED |

**Screenshots (to be taken by the team on a laptop with Docker)** — save them in `docs/screenshots/phase4/`
(file names in [`screenshots/phase4/README.md`](screenshots/phase4/README.md)): flow list, flow source/topology,
successful execution topology (green), Gantt, logs of a successful task, Outputs of `row_counts` for execution 1 and 2,
psql counts before/after, `failure_demo` topology (red) and the ERROR log lines.

## 13. Files created or changed in Phase 4

| File | Change | Why |
|---|---|---|
| `docker-compose.yml` | + `kestra`, `kestra_postgres`, 2 volumes; env of `ingestion`/`transform` moved into shared anchors (same values) | Kestra on the same network, with the same settings as the jobs |
| `Dockerfile.kestra` (new) | `kestra/kestra:v2.0.13` + `/opt/pipeline-venv` with `scripts/requirements.txt` | the Process runner needs psycopg/requests inside Kestra |
| `flows/main_pipeline.yaml` (new) | the end-to-end flow | Steps 2 and 4 |
| `flows/main_failure_demo.yaml` (new) | safe failure demo | Demo C |
| `flows/README.md` | rewritten (was the Phase 1 plan) | rules for flow files |
| `scripts/main.py` | + commands `clean`, `load-core`, `counts` | separate Cleaning and Loading tasks; counts for the demo |
| `scripts/transformation.py` | `transform` split into `_clean_and_validate()` + `_load_and_report()` (same code); new `clean_step`, `load_core`, `counts`, hand-off helpers | no duplicated logic; safe hand-off between tasks |
| `scripts/logger.py` | ERROR lines to stderr, others to stdout | Kestra shows stderr lines as ERROR |
| `sql/idempotency_check.sql` (new) | read-only counts + duplicate / orphan checks | idempotency proof (psql and Kestra) |
| `tests/test_phase4.py` (new) | 15 tests | hand-off, CLI, flow files, Compose wiring |
| `.env.example` | + `KESTRA_*` placeholders | configuration without secrets |
| `README.md`, `scripts/README.md` | Phase 4 sections | how to run and monitor |
| `docs/phase4_notes.md`, `docs/phase4_defense_guide.md`, `docs/test_logs/phase4/`, `docs/screenshots/phase4/README.md` (new) | documentation and evidence | Step 5 |
