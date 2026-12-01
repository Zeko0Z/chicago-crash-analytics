# Phase 4 – Lab Defense Guide (live demo script + individual questions)

Read with [`phase4_notes.md`](phase4_notes.md). Every member must be able to answer every question below;
the TA asks individual questions across the whole pipeline.

## 0. Before the lab (the day before)

1. Pull the repository, `cp .env.example .env`, set all passwords (Kestra password: ≥ 8 characters, an upper-case letter and a digit).
2. `docker compose up -d --build` — the first build downloads the Kestra image; do it at home, not on the lab Wi-Fi.
3. Open http://localhost:8080, log in, run `main_pipeline` once with **`download`** (real 1.1 M rows). Check that all 5 tasks are green.
4. Run it a second time with **`reuse_last_file`**, then `failure_demo`, then `main_pipeline` again. Take the 12 screenshots in `docs/screenshots/phase4/`.
5. Keep `data/raw/` on the demo laptop: the live demo then needs no internet.
6. Agree who says what (suggested split below; change it if you prefer).

| Part | Suggested speaker | Content |
|---|---|---|
| Intro + architecture (2 min) | Zeyad Nasr Elden Mohamed | why orchestration, the diagram in phase4_notes §2, Compose services |
| Flow file + schedule (2 min) | Abdelrhamn Mohamed Saad | `flows/main_pipeline.yaml`: tasks, Process runner, inputs, concurrency, trigger |
| Demo A – successful run (3 min) | Mohamed Magdy | Execute, topology, Gantt, logs, outputs |
| Demo B – idempotency (3 min) | Ahmed Mohamed Wageh | counts before → run → counts → run again → counts |
| Demo C – failure + debugging (3 min) | Ahmed Maged Saaed | failure_demo, red task, ERROR logs, recovery |

## 1. Live demo script

### Demo A — successful execution

| Step | Do | Say |
|---|---|---|
| 1 | Terminal: `docker compose ps` | "Four services run on one network, `crashes_net`: our database, pgAdmin, Kestra and Kestra's own metadata database. Kestra was added to the same Compose file." |
| 2 | Show `docker-compose.yml`, service `kestra` | "Same environment anchor as the ingestion and transform jobs, so Kestra's tasks connect to host `postgres`, port 5432. The scripts and SQL are mounted read-only: Kestra runs the repository's code unchanged." |
| 3 | Browser http://localhost:8080 → Flows → `chicago.crashes` → `main_pipeline` | "Kestra loaded this flow from `flows/main_pipeline.yaml` at start-up." |
| 4 | Open the YAML (Edit) | "Five tasks in strict order: ingestion, cleaning, postgres_loading, sql_quality_checks, row_counts. Each one only calls an existing command `python -m scripts.main …`. No business logic and no password in the flow." |
| 5 | **Execute** → `ingestion_mode = reuse_last_file` → Execute | "`reuse_last_file` reloads the last downloaded export, so we need no internet here. `download` fetches a fresh one; the schedule uses `download`." |
| 6 | Topology tab while it runs | "A task starts only when the previous one is green. If a script exits with a non-zero code, the task turns red and the rest is skipped." |
| 7 | When all 5 are green: Gantt, then Logs of `postgres_loading` | "Here: the hand-off was verified by SHA-256, the load ran in one transaction, Gate 2 ran 40 checks before COMMIT." |
| 8 | Outputs of `row_counts` | "The final task writes the row counts as Kestra outputs: raw, core, dimensions, 0 duplicate ids, 0 orphan foreign keys." |

### Demo B — idempotency (two runs, same data)

| Step | Do | Say |
|---|---|---|
| 1 | Terminal: `docker compose exec postgres psql -f /sql/idempotency_check.sql` | "Counts **before**. Note `core.crashes rows` and the three 'must be 0' lines." |
| 2 | Kestra: Execute `main_pipeline` (`reuse_last_file`) → wait for green | "First run." |
| 3 | Same psql command | "Counts after run 1." |
| 4 | Execute again → green | "Second run on exactly the same data." |
| 5 | Same psql command, then: `docker compose exec postgres psql -c "SELECT count(*), count(DISTINCT crash_record_id) FROM core.crashes"` | "Every data count is identical. Only `ingestion_runs` and `cleaning_runs` grow by one: they are audit logs, one row per run by design. `count(*)` equals `count(DISTINCT id)`, so there are no duplicates." |
| 6 | Explain | "Raw: TRUNCATE + COPY in one transaction. Dimensions: ON CONFLICT DO NOTHING on a UNIQUE label. Fact: TRUNCATE + INSERT in the same transaction as the quality gate. So a re-run replaces, it never appends." |

### Demo C — failed task and debugging

| Step | Do | Say |
|---|---|---|
| 1 | Flows → `failure_demo` → Execute | "This flow is a safe failure: it runs our Phase 3 bad-data test on isolated copies (schema `qa_test`). Production tables are never touched." |
| 2 | Topology | "Task 1 green, task 2 red, task 3 not run: the dependency stops the chain." |
| 3 | Logs → filter level **ERROR** | "Kestra shows our ERROR lines in red: `FAILED RULE PK01, NR01, FK01, RC02` and `PIPELINE HALTED`. The script exited with code 3, the quality-failure code. The error branch logged which task failed." |
| 4 | Outputs: compare `row_counts_before` and `row_counts_after_failure` | "Same counts: the failure changed nothing in production." |
| 5 | Optional: `docker compose exec postgres psql -c "SELECT run_id, status, failed_step, error_message FROM staging.cleaning_runs ORDER BY started_at DESC LIMIT 3"` | "Our own run log records the failed step and the error too." |
| 6 | Execute `main_pipeline` again → green | "Recovery: fix the cause, then Restart or Execute again. Re-running is safe because the pipeline is idempotent." |

## 2. Individual questions and answers

**What is workflow orchestration?**
Software that runs the steps of a pipeline in the right order, on a schedule or on demand, waits for each step to succeed,
stops or alerts on failure, and keeps a history and logs of every run. Before Phase 4 a person ran our commands by hand.

**Why Kestra?**
It is the tool of the course, open source, runs in Docker next to our database, and describes a workflow in a short YAML file
that can live in Git. It has a web UI with topology, Gantt and logs, cron schedules, concurrency limits and error handlers built in.
Airflow would need Python DAG code and more services (scheduler, webserver, metadata DB, workers).

**What is a YAML workflow (flow)?**
A text file that declares the flow: `id`, `namespace`, `inputs`, `tasks` (run in order), `errors` (run on failure), `triggers`
(schedules) and settings such as `concurrency`. Kestra reads it and builds the execution graph. Ours is `flows/main_pipeline.yaml`.

**How does Kestra communicate with the Docker services?**
The `kestra` container is on the same Compose network `crashes_net`. Docker's internal DNS resolves service names, so the scripts
reach the database at host `postgres`, port `5432`. Kestra reaches its own database at `kestra_postgres:5432`. Our tasks use the
**Process task runner**: they run as child processes inside the Kestra container, which has the pipeline's Python packages
(`Dockerfile.kestra`) and the repository's `scripts/` and `sql/` mounted read-only.

**How does Kestra connect to PostgreSQL?**
Two connections. (1) Kestra's own metadata (flows, executions, logs, queue): JDBC to `kestra_postgres`, configured in
`KESTRA_CONFIGURATION`. (2) Our data: the Python scripts connect with psycopg 3 using `DB_HOST=postgres`, `DB_PORT=5432` and
`POSTGRES_*` from the container environment, which Compose fills from `.env`. No password is in the flow file.

**What is idempotency?**
Running the same operation once or many times gives the same result. For us: running the flow twice on the same data gives
the same rows, with no duplicates.

**How do we prevent duplicate records?**
Raw: `TRUNCATE` + `COPY` in one transaction (replace, never append). Dimensions: `INSERT … ON CONFLICT DO NOTHING` on a `UNIQUE`
label. Fact: `TRUNCATE` + `INSERT` in the same transaction as Gate 2, plus the PRIMARY KEY on `crash_record_id`. Cleaning removes
duplicates that come from the source (rules C03/C04). `concurrency.limit: 1` and a PostgreSQL advisory lock stop two runs writing
at once. Proof: `sql/idempotency_check.sql` before and after two runs.

**What happens when a task fails?**
The script logs the reason and exits with 1, 2 or 3. Kestra marks the task FAILED, skips the following tasks, marks the execution
FAILED and runs the `errors` branch (an ERROR log naming the failed task). The database keeps its last good data, because every
load is one transaction and Gate 2 rolls back. We fix the cause and Restart or run again.

**What are execution logs and topology?**
Logs: every line the task printed, with time, level and task id (our ERROR lines appear as ERROR because the logger sends them to
stderr). Topology: the graph of the tasks of one execution, coloured by state — it shows the order/dependencies and which task failed.
The Gantt view shows when each task started and how long it took.

**What is a cron trigger?**
A schedule written as five fields: minute, hour, day of month, month, day of week. Ours is `0 3 * * *` with `timezone: Africa/Cairo`:
every day at 03:00 Cairo time. `recoverMissedSchedules: NONE` means a laptop that was off does not start a big run when it wakes up.
To change it, edit `cron`; to disable it, `disabled: true` or the Triggers tab.

**How do Phase 2, 3 and 4 work together?**
Phase 2 brings the data in untouched (`staging.crashes_raw`). Phase 3 cleans, validates, loads the star schema and checks quality.
Phase 4 does not change them: Kestra runs their commands in order, on a schedule, with logs, and stops on failure.

**Why did you split `transform` into `clean` and `load-core`?**
The assignment shows Cleaning and PostgreSQL Loading as separate steps, and separate tasks make the topology show which one failed.
Both commands call the same functions as `transform` (no second implementation). A hand-off file passes the clean file, its SHA-256
and a fingerprint of the raw table; loading refuses if anything changed between the two tasks.

**What if someone runs a new ingestion between the cleaning and loading tasks?**
Inside Kestra it cannot happen (concurrency 1). Outside, `load-core` sees that `staging.crashes_raw` changed (row count, source file,
load time), refuses with exit 1, and marks the run FAILED. Run the flow again.

**Why the Process runner and not the Docker runner?**
The Docker runner needs the Docker socket inside Kestra and absolute host paths for the data folders, which differ on each laptop
(Windows paths). The Process runner works with the relative bind mounts on every OS. Trade-off: no container isolation per task.

**Why a separate database for Kestra?**
Kestra creates many tables of its own. Keeping them in `kestra_postgres` means the crash database only holds our schemas, and either
can be reset without touching the other.

**Where are the secrets?**
Only in `.env`, which is in `.gitignore`. `.env.example` holds placeholders. Compose passes them as environment variables; flows
contain none. Ports are bound to `127.0.0.1`.

**What does exit code 2 / 3 mean?**
2 = Gate 1 (pre-load validation of the clean file) failed: nothing was written to `core`. 3 = a mandatory quality check failed: the
load was rolled back. 1 = any other error. 0 = success.

**How would you get an alert when the scheduled run fails?**
Add a notification task (e-mail, Slack, Teams) to the `errors` branch, with the webhook URL stored as a Kestra secret. It is not
configured in this project.

**What was tested, and what was not?**
Tested in the sandbox with real PostgreSQL 16 and synthetic data: the new commands, the flow order, three runs with identical counts,
the failure demo, the hand-off safety checks, and the old Phase 2/3 commands (`docs/test_logs/phase4/`). Not tested there: building
and running the Kestra container and the UI (no Docker image downloads) — check those on your laptop before the lab and keep the screenshots.
