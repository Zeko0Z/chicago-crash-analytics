# scripts/ – Python ingestion (Phase 2)

The Python package that moves the City of Chicago crash data into the raw layer of PostgreSQL.
It runs in Docker as the `ingestion` service (see the main README). Entry point: `python -m scripts.main`.

## Files

| File | Job |
|---|---|
| `main.py` | Command line: `run` (default), `check`, `extract`, `load [--file]`, `profile`; Phase 3: `transform`, `quality`, `bad-data-test`; Phase 4 (Kestra tasks): `clean`, `load-core`, `counts`. Prints the summary block, writes the run log, returns the exit code (0 ok, 1 error, 2 Gate 1, 3 quality). |
| `transformation.py` | Phase 3 orchestrator. Phase 4 splits `transform` into `clean` (steps 1-3 + hand-off file `data/clean/handoff_latest.json` with SHA-256 checksums and a raw-table fingerprint) and `load-core` (steps 4-6, refuses if anything changed in between); `counts` runs `sql/idempotency_check.sql`. |
| `config.py` | Reads settings from environment variables (Docker) or `.env` (local runs). Same variable names as `docker-compose.yml`. |
| `logger.py` | Console + rotating file log (`logs/ingestion.log`), UTC timestamps, summary block. ERROR lines go to stderr (Kestra shows them as ERROR), the others to stdout. |
| `columns.py` | The 49 source columns of `staging.crashes_raw`, the CSV→table mapping **by header name**, and the expected type of each column. |
| `extract.py` | API pre-flight (row count, metadata), streamed download of the CSV export to `data/raw`, retries, CSV validation, manifest, retention. |
| `database.py` | psycopg 3 connection with retries, checks of `staging.crashes_raw`, run log `staging.ingestion_runs`, advisory lock. |
| `load_staging.py` | Full refresh: `TRUNCATE` + `COPY` in one transaction, three-way row reconciliation, partial-export guard. |
| `profiling.py` | Read-only SQL profiling of `staging.crashes_raw`. Writes `docs/profiling_report.md/.json` and the summary in `docs/phase2_notes.md`. |
| `requirements.txt` | `requests`, `psycopg[binary]`, `python-dotenv`, `pytest`. |

## What changed compared with the Phase 1 plan

| Phase 1 plan | Phase 2 decision | Why |
|---|---|---|
| CSV for the full load, JSON API with paging for daily loads | CSV export for every run (full refresh); JSON API only for the row count and metadata | One consistent snapshot, the untouched publisher file, no paging over a table that changes daily. Incremental loading is a Phase 3 option. |
| `transform_core.py` in Phase 2 | Moved to Phase 3 | The Phase 2 brief separates raw ingestion from cleaning/transformation. |
| pandas | Not used | Streaming with the `csv` module keeps memory at ~64 MB for 1.1 M rows. |
| `COPY` into staging | Implemented | ~13 s for 1.1 M rows in our test. |

## Rules the loader follows (raw layer)

* Every value is copied as text, exactly as in the file. No trimming, casting, de-duplication or label changes.
* An empty CSV field becomes SQL `NULL` (the CSV meaning of "no value"; PostgreSQL `COPY` default).
* `_source_file` = landing file name; `_loaded_at` = transaction time (`DEFAULT now()`).
* The header must contain exactly the 49 expected columns (any order). Otherwise the run stops before touching the database.

## Connection

* Inside Docker: host `postgres`, port `5432` (set in `docker-compose.yml`).
* On your computer: host `localhost`, port `POSTGRES_PORT` from `.env`.
