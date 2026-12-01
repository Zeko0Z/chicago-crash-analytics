# flows/ – Kestra flow definitions (Phase 4)

Kestra loads every `*.yaml` file in this folder when the `kestra` container starts
(local flow sync, `micronaut.io.watch` in `docker-compose.yml`). Full explanation:
[`docs/phase4_notes.md`](../docs/phase4_notes.md).

| File | Flow (namespace `chicago.crashes`) | Purpose |
|---|---|---|
| [`main_pipeline.yaml`](main_pipeline.yaml) | `main_pipeline` | The end-to-end pipeline: **ingestion → cleaning → postgres_loading → sql_quality_checks → row_counts**. Daily schedule at 03:00 `Africa/Cairo`; can be run manually from the UI. |
| [`main_failure_demo.yaml`](main_failure_demo.yaml) | `failure_demo` | Safe failure demonstration: the existing bad-data test (Scenario B) fails on isolated copies with exit code 3; production tables are not changed. |

## Rules for files in this folder

- **The file name must start with `main_`** (or be `<namespace>.<flow id>.yaml`). Kestra's local
  flow sync reads the tenant from the file name, and the open-source edition has one tenant, `main`.
  A file such as `failure_demo.yaml` would be put in a tenant called `failure` and not appear in the UI.
- Kestra keeps this folder and the UI in sync: a flow edited and saved in the UI is written back
  to its file here. Commit the file after a UI edit.
- On Windows/macOS, Docker Desktop may not forward file-change events into the container. After
  editing a file here, restart Kestra (`docker compose restart kestra`) or paste the YAML in the UI editor.
- No passwords in flow files: the tasks read the database settings from the Kestra container's
  environment, which Docker Compose fills from `.env`.
- Each task only calls an existing pipeline command (`python -m scripts.main <command>`). Business
  logic stays in `scripts/` and `sql/`.
