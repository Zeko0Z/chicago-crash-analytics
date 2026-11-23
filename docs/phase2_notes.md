# Phase 2 – Data Ingestion and Raw Storage: Technical Notes

**Project:** Chicago Traffic Crash Analytics  **Dataset:** City of Chicago, *Traffic Crashes – Crashes* (`85ca-t3if`)  **Scope:** Python ingestion, raw landing layer, logging, Docker, raw-data profiling

## 1. Phase 2 overview

Phase 2 adds a containerised Python pipeline that copies the official crash dataset, **unchanged**, into the raw layer built in Phase 1. One command (`docker compose run --rm ingestion`) runs four steps: **check → extract → load → profile**. Each run is logged to the console, to `logs/ingestion.log` and to the table `staging.ingestion_runs`. Cleaning, type casting and filling `core` are deliberately left to Phase 3. The Phase 1 diagram put "transform into core" inside the Python box. The Phase 2 brief separates ingestion from transformation, so `core.crashes` stays empty for now.

## 2. Data source and extraction method

| Item | Value |
|---|---|
| Data file | CSV export `https://data.cityofchicago.org/api/views/85ca-t3if/rows.csv?accessType=DOWNLOAD` |
| Pre-flight calls | SODA JSON API: row count (`$select=count(*)`) and metadata `api/views/85ca-t3if.json` (column list, last update) |
| Size (API, 21 Nov 2026) | **1,115,182 rows**, 49 published columns, source last updated 20 Nov 2026 16:59 UTC |

**Why the CSV export, not the paged JSON API:**

1. **One snapshot.** One request returns the whole dataset. With the JSON API, 1.1 M rows at the default page size of 1,000 need more than 1,100 requests. The data is updated daily, so rows can move between pages, and a paged read can skip or repeat rows.
2. **An untouched copy.** The export is the publisher's own file, which we keep byte for byte. The JSON API changes the representation. Empty fields are left out of the records, `LOCATION` becomes a nested GeoJSON object, dates are in ISO format, and `NOT_RIGHT_OF_WAY_I` is renamed `private_property_i` (all observed on the live API).
3. **Fast loading.** PostgreSQL `COPY` reads CSV natively.

*Trade-off:* the export cannot be filtered on the server, so every run downloads the full file. An incremental `$where` mode is a Phase 3 option.

## 3. Python ingestion architecture

| Module (`scripts/`) | Responsibility |
|---|---|
| `config.py` | Settings from environment variables / `.env`; no secret in code |
| `logger.py` | Console + rotating file log (UTC times), final summary block |
| `columns.py` | 49-column contract; maps CSV headers to table columns **by name** (export order differs from table order) |
| `extract.py` | API pre-flight, streamed download, CSV validation, manifest, file retention |
| `database.py` | psycopg 3 connection with retries, table checks, run log, advisory lock |
| `load_staging.py` | Full refresh with `TRUNCATE` + `COPY` in one transaction, row reconciliation |
| `profiling.py` | Read-only SQL profiling → `docs/profiling_report.md` / `.json` |
| `main.py` | CLI: `run` (default), `check`, `extract`, `load [--file]`, `profile`; exit code 0/1 |

Memory use stays flat. The download is streamed to disk in 1 MB chunks, and the file is read one record at a time (pandas is deliberately not used). In a full-size test with 1,115,182 synthetic rows (594 MB), peak RAM was 64 MB, `COPY` took 13 s and profiling took 86 s.

## 4. Error handling

- **Network:** connect timeout 15 s, read timeout 300 s. Connection errors, timeouts, broken streams and HTTP 408/429/5xx are retried with exponential back-off (3 attempts). Permanent errors (403, 404) fail at once.
- **Bad files:** the download is written to a `.part` file. It becomes a landing file only after it is complete, every record has 49 fields, and the header matches the table (schema-drift check). An HTML error page is rejected.
- **Database:** connection retries while PostgreSQL starts. A wrong password fails fast with a hint. `TRUNCATE` and `COPY` run in **one transaction**, so any error rolls back to the previous snapshot. A 30 s lock timeout stops the load from waiting forever. An advisory lock prevents two loads from running at once. A file with fewer than 90 % of the current rows is refused unless `--force` is given (protection against partial exports).
- **Every failure** is logged with its cause and stored as `FAILED` in `staging.ingestion_runs`, and the process exits with code 1 (ready for Kestra in Phase 3).

## 5. Raw data storage design

The raw layer has two copies:

- **Landing file:** `data/raw/crashes_<run_id>.csv`, byte-identical to the download. A `.manifest.json` beside it records the URL, size, SHA-256 checksum and record count. The file is Git-ignored, and the newest 3 are kept.
- **`staging.crashes_raw`:** the Phase 1 design, unchanged: 49 `TEXT` columns plus `_source_file` and `_loaded_at`.

Values are never trimmed, cast, de-duplicated or relabelled. The only representation rule is CSV's own: an empty field is stored as SQL `NULL`.

**Loading strategy: full refresh (snapshot replace).** Every run replaces the whole table with the newest export, inside one transaction.

- *Pros:* simple; idempotent (a re-run never creates duplicates); the table always equals the source; amended and deleted reports are handled automatically.
- *Cons:* each run downloads about 1.1 M rows again, and the table keeps no history (history lives in the landing files and `ingestion_runs`).

Incremental loading (`$where` on an update time, then an upsert) costs less per run, but it cannot see deleted reports and it needs a key-based merge. That merge is a transformation concern, so it is left to Phase 3.

## 6. PostgreSQL connection and Docker networking

`ingestion` is a third Compose service built from `Dockerfile` (`python:3.12-slim`, non-root user).

- It joins `crashes_net` and starts only when `postgres` is **healthy** (`depends_on: condition: service_healthy`).
- It connects to host **`postgres`** on port **5432**. Inside a container, `localhost` means the container itself.
- Credentials come only from `.env`.
- It is a one-shot job under the `ingestion` profile, so `docker compose up -d` behaves exactly as in Phase 1.
- Bind mounts: `data/raw`, `logs` and `docs`.

Phase 1 services, volumes and the network are preserved. The `postgres` service gained three small additions: `PGUSER`/`PGDATABASE` variables, a read-only `./sql:/sql` mount (so `psql` commands need no shell quoting on Windows), and the init script `03_ingestion_runs.sql`.

## 7. Logging and ingestion metrics

Each run records the following:

- start and end time (UTC) and duration
- source URL, connection status and API row count
- extraction status, file size and SHA-256
- records fetched, rows loaded and rows replaced
- database status, and the error if there was one

The same metrics go to four places:

- the console
- `logs/ingestion.log`, which also holds DEBUG tracebacks
- `logs/runs.jsonl`, which is written even when the database is down
- `staging.ingestion_runs`, which you can check with `sql/verify_raw_load.sql`

## 8. Raw data profiling results

`scripts/profiling.py` runs only `SELECT` queries on `staging.crashes_raw` and checks:

- missing values (NULL, blank, and "disguised" labels such as UNKNOWN)
- fully duplicated rows and repeated `CRASH_RECORD_ID`
- Y/N flags and label sets
- values that do not match the expected type (numbers, dates, POINT)
- impossible and future dates
- 11 range rules and 4 cross-column consistency rules

It uses 25 rules in total. Bad values are counted, never "fixed": casts happen only inside the queries, and `pg_input_is_valid()` (PostgreSQL 16) catches dates such as 02/30/2020.

### 8a. Verified on the loaded data (written automatically by the profiler)

<!-- PROFILE-SUMMARY:START -->
_Verified on the loaded data: 1,115,837 rows from `crashes_20261123T050910Z-1328e9.csv` (loaded 2026-11-23 05:15:44.879752+00:00). Generated 2026-11-23T05:17:09+00:00 by `scripts/profiling.py`. Full report: [`profiling_report.md`](profiling_report.md)._

- Columns with no missing value: **22 of 49**.
- Duplicates: 0 extra rows share a CRASH_RECORD_ID (0 ids); 0 rows are exact copies of another row.
- 11 of 49 columns are at least 50% empty: workers_present_i 99.86%, dooring_i 99.68%, work_zone_type 99.6%, work_zone_i 99.47%, photos_taken_i 98.53%, statements_taken_i 97.56%, not_right_of_way_i 95.56%, crash_date_est_i 92.79%, lane_cnt 82.16%, intersection_related_i 77.08%, hit_and_run_i 68.58%.
- Disguised missing values (UNKNOWN / OTHER / UNABLE TO DETERMINE / NOT APPLICABLE): sec_contributory_cause 77.36%, prim_contributory_cause 44.73%, road_defect 21.11%, roadway_surface_cond 10.22%, device_condition 8.51%, weather_condition 6.58%, traffic_control_device 5.54%, lighting_condition 5.09%.
- Non-numeric or badly formatted values in typed columns: none.
- Invalid dates: none.
- R05 Speed limit not a multiple of 5 (likely typing error) (posted_speed_limit): 827 row(s) (0.07%) [WARN].
- R07 More than 12 lanes (not realistic) (lane_cnt): 190 row(s) (0.02%) [WARN].
- R10 Coordinate is 0 (placeholder for unknown location) (latitude, longitude): 75 row(s) (<0.01%) [WARN].
- R04 Speed limit above 70 mph (city streets) (posted_speed_limit): 66 row(s) (<0.01%) [WARN].
- D03 Police notified BEFORE the crash happened (date_police_notified): 1 row(s) (<0.01%) [WARN].
<!-- PROFILE-SUMMARY:END -->

### 8b. Verified on the source through the Socrata API (21 Nov 2026)

These are server-side counts and serve as an independent cross-check. Expect small differences after daily updates. The API also served one repeated aggregate query from a cache (the damage totals still matched the 12 Nov figures), which is one more reason to profile our own copy.

| Check | Result |
|---|---|
| Rows / duplicate `CRASH_RECORD_ID` | 1,115,182 / **none** |
| `crash_date` range | 2013-03-03 → 2026-11-20; **99,242 (8.9 %) before Sept 2017** (partial city coverage) |
| More than 90 % empty | workers_present_i 99.86 %, dooring_i 99.68 %, work_zone_type 99.60 %, work_zone_i 99.47 %, photos_taken_i 98.53 %, statements_taken_i 97.56 %, not_right_of_way_i 95.56 %, crash_date_est_i 92.79 % |
| 50–90 % empty | lane_cnt 82.15 %, intersection_related_i 77.08 %, hit_and_run_i 68.58 % |
| Less than 5 % empty | report_type 3.45 %, latitude 0.78 % (8,753), idot_control_no 0.25 %, most_severe_injury 0.22 %, injuries_total 0.21 % |
| Out of range | latitude = 0: 75; posted_speed_limit > 70: 66 (max 99); lane_cnt > 12: 190 (max **1,191,625**) |
| Inconsistent | police notified before the crash: 1 |
| Disguised missing | primary cause `UNABLE TO DETERMINE`: 441,257 (39.6 %) |

## 9. Discovered data quality issues (input for Phase 3)

1. **Sparse Y/N flags.** An empty flag usually means "not marked". Mapping it to `FALSE` must be a documented Phase 3 rule, not a guess at load time.
2. **Disguised missing values.** `UNABLE TO DETERMINE`, `NOT APPLICABLE` and `UNKNOWN` appear in causes, weather and lighting. The Phase 1 views already exclude them where the questions need it.
3. **Implausible numbers.** `lane_cnt` reaches 1,191,625, and some speed limits are above 70 mph or not multiples of 5.
4. **Placeholder and missing coordinates.** Some coordinates are `0`, and about 0.8 % are empty.
5. **Coverage.** City-wide data only starts in Sept 2017. The analysis window (2018–2025) already excludes the earlier rows.
6. **Text-only formats.** Dates are `MM/DD/YYYY HH:MI:SS AM` text with no time zone, and `LOCATION` repeats latitude/longitude.
7. **A few inconsistent timestamps,** for example police notified before the crash.

## 10. Preparation for Phase 3

- **Transform from `staging`, not from the CSV.** Use the casts that profiling validated: `to_timestamp(crash_date, 'MM/DD/YYYY HH12:MI:SS AM')`, Y/N → `BOOLEAN`, `NULLIF` for 0 coordinates, and range filters for `lane_cnt` and speed. Then upsert into `core.crashes` with `ON CONFLICT (crash_record_id)`.
- **Kestra.** Run the image `chicago-crashes-ingestion:phase2` and branch on the exit code (0/1). Then run `sql/quality_checks.sql`: its staging checks A01–A06 now run on real data, and C01 will report failures until `core` is filled. Then run the transformations and refresh the views.
- **Lineage.** `staging.ingestion_runs` and `_source_file` link every core load back to its landing file and checksum.
