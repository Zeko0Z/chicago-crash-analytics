# Phase 4 screenshots – to be captured on a laptop with Docker

This folder holds the screenshots the Phase 4 brief asks for. **They do not exist yet**: Kestra could not run in
the development sandbox (no access to Docker Hub). Take them during the rehearsal run, save them here with
these exact names (PNG), commit them, and the links in `docs/phase4_notes.md` §12 will work.

| # | File name | What to capture | How |
|---|---|---|---|
| 1 | `01_flows_list.png` | Flows page filtered on namespace `chicago.crashes` showing `main_pipeline` and `failure_demo` | Flows → search `chicago` |
| 2 | `02_flow_topology_editor.png` | `main_pipeline` → Edit, YAML on the left and the topology on the right | Flow → Edit |
| 3 | `03_execution1_topology_success.png` | execution 1: 5 green boxes ingestion → … → row_counts | Execution → Topology |
| 4 | `04_execution1_gantt.png` | the same execution, Gantt tab, durations visible | Execution → Gantt |
| 5 | `05_execution1_logs_loading.png` | Logs of `postgres_loading`: `Continuing run …`, `Result: 40 checks, 40 PASS`, `COMMIT` | Logs → filter task |
| 6 | `06_execution1_outputs_row_counts.png` | Outputs of `row_counts` (execution 1) | Execution → Outputs |
| 7 | `07_psql_counts_after_run1.png` | terminal: `docker compose exec postgres psql -f /sql/idempotency_check.sql` after run 1 | terminal |
| 8 | `08_execution2_topology_success.png` | execution 2 (second run), all green | Execution → Topology |
| 9 | `09_psql_counts_after_run2.png` | the same query after run 2 – identical counts | terminal |
| 10 | `10_failure_demo_topology_failed.png` | `failure_demo`: task 2 red, task 3 not run | Execution → Topology |
| 11 | `11_failure_demo_error_logs.png` | Logs filtered on ERROR: `FAILED RULE FK01/NR01/PK01/RC02`, `PIPELINE HALTED`, `report_failed_task` | Logs → level ERROR |
| 12 | `12_schedule_trigger.png` | `main_pipeline` → Triggers tab: `daily_schedule`, cron `0 3 * * *`, next date | Flow → Triggers |
