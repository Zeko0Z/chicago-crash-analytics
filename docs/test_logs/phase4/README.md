# Phase 4 test logs – what was run, where, and what it proves

> **Read this first.** These logs were produced in the development sandbox on **29 Nov 2026**, not
> inside Kestra. The sandbox cannot pull Docker images (Docker Hub is blocked) or download Kestra,
> and cannot reach the Chicago Data Portal. So:
>
> - the **project's own code** (Phase 2, 3 and the new Phase 4 commands) ran unchanged against a
>   **real PostgreSQL 16.15** server initialised with the same four init scripts as the `postgres` container;
> - the **flow files** `flows/main_pipeline.yaml` and `flows/main_failure_demo.yaml` were executed by
>   [`lab_tools/flow_runner.py`](lab_tools/flow_runner.py), a small sequential runner that follows the flow
>   file exactly (task order, stop on the first non-zero exit code, `errors` handler, Pebble expressions
>   used by these flows, `::{"outputs":…}::` lines). **It is not Kestra.** The Kestra UI, its topology
>   view and screenshots must be produced on a machine with Docker (see `docs/phase4_notes.md` §12);
> - the source was a **synthetic CSV export** (20,001 records in the real column format, including one
>   exact duplicate row and a few invalid values) served by [`lab_tools/fake_portal.py`](lab_tools/fake_portal.py);
> - psycopg could not be installed, so [`lab_tools/shim/psycopg`](lab_tools/shim/psycopg/__init__.py) gave the
>   scripts the small part of the psycopg 3 API they use, on top of libpq (the official C client). The
>   Docker images use the real `psycopg[binary]` package from `scripts/requirements.txt`.
>
> The row counts below are therefore **lab counts (20,001 synthetic rows), not the real 1.1 M rows.**

## Files

| File | What it shows | Result |
|---|---|---|
| `00_pytest.txt` | full unit-test suite (Phase 2 + 3 + 15 new Phase 4 tests) | 100 passed |
| `counts_0_fresh_database.txt` | `sql/idempotency_check.sql` on a freshly initialised database | all 0 |
| `exec_1_main_pipeline_download.log` | execution 1 of `main_pipeline` (ingestion_mode = download) | SUCCESS, 5/5 tasks |
| `counts_1_after_execution_1.txt` | counts after execution 1 | raw 20,001 · core 20,000 · duplicates 0 · orphan FKs 0 |
| `exec_2_main_pipeline_download.log` | execution 2, same source data | SUCCESS, 5/5 tasks |
| `counts_2_after_execution_2.txt` | counts after execution 2 | **identical** to execution 1 (only the two run-log tables grew by 1) |
| `exec_3_main_pipeline_reuse_last_file.log` + `counts_3_…` | execution 3 with ingestion_mode = reuse_last_file | SUCCESS, counts identical again |
| `direct_queries.txt` | `count(*)` vs `count(DISTINCT crash_record_id)`, `GROUP BY … HAVING count(*) > 1` on core and a dimension, run logs | 20,000 = 20,000, 0 duplicate rows |
| `exec_4_failure_demo.log` | `failure_demo` flow | FAILED at `quality_gate_with_planted_bad_data` (exit 3, FAILED RULE FK01/NR01/PK01/RC02); next task NOT RUN; error handler logged the failed task id; counts before = after |
| `exec_5_recovery_main_pipeline.log` | `main_pipeline` again after the failure | SUCCESS |
| `02_failure_modes_clean_to_load.txt` | the hand-off between the Cleaning and Loading tasks: load twice, raw changed in between, clean file modified, bad value + Gate 2 ROLLBACK, recovery | every unsafe case refused (exit 1 / exit 3), data unchanged; recovery exit 0 |
| `regression_phase2_phase3_commands.txt` | the existing commands after the Phase 4 changes: `check`, `transform`, `quality`, `bad-data-test` | 0, 0, 0, 3 (3 is the expected result of the bad-data test) |

Raw rows (20,001) are one more than distinct ids (20,000) because the synthetic **source file itself**
contains one exact duplicate row. The raw layer keeps the source unchanged; cleaning rule C03 removes the
copy, so `core.crashes` has 20,000 rows. The raw count stayed 20,001 on every re-run: re-running adds nothing.

## Reproduce in a sandbox without Docker (optional)

`lab_tools/` holds the scripts used above (fake portal, runner, psycopg stand-in, the evidence scripts).
They have sandbox paths written in them and are kept only so the evidence can be checked. They are not
part of the pipeline and are not used by Docker or Kestra.
