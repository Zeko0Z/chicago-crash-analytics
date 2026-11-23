# flows/ – Kestra orchestration (planned for a later phase, not part of the Phase 3 brief)

This folder will hold the Kestra flow definitions (YAML). **No flows exist yet.** The Phase 3 brief covers cleaning, modeling and data quality; the pipeline commands are already orchestration-ready (exit codes 0 / 1 / 2 / 3).

## Planned flow: `chicago_crashes_daily`

| Step | Task | What it does |
|---|---|---|
| 1 | Schedule trigger | Runs once a day (the source is updated daily). |
| 2 | Docker task | Runs the pipeline image `chicago-crashes-pipeline:latest`: command `run` (Phase 2 ingestion), then command `transform` (Phase 3). Exit code 0 = continue; 1, 2 or 3 = stop and alert. Each run is also recorded in `staging.ingestion_runs`. |
| 3 | PostgreSQL query task | Runs `sql/quality_checks.sql`; fails the run if any `ERROR` check has `failed_rows > 0`. |
| 4 | PostgreSQL query task | Refreshes reporting objects (e.g. materialized versions of the `analytics` views if needed for speed). |
| 5 | Notification | Sends an alert when a run fails, with the failed check names. |

## Planned set-up

- Kestra will be added as a third service in `docker-compose.yml` on the same `crashes_net` network, so it reaches the database at host `postgres`, port `5432`.
- Database credentials will be passed to Kestra as secrets from `.env`, never written in the flow files.
- Retries with back-off will handle temporary API errors.
