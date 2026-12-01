# Cleaning Report - raw -> clean (Phase 3)

> Generated automatically by `scripts/transformation.py` from the rows really read from `staging.crashes_raw`. Rules: [DATA_QUALITY.md](../DATA_QUALITY.md).

- **Run id:** `20261201T125915Z-91ab3e`  **Raw snapshot:** `crashes_20261201T115234Z-4ef34b.csv` (loaded 2026-12-01 12:57:04.507789+00:00)

## Row counts (before / after)

| Step | Rows |
|---|---:|
| Raw rows read from `staging.crashes_raw` | 1,117,933 |
| **Clean rows (loaded into `core.crashes`)** | **1,117,933** |
| Check: raw − rejected − clean | 0 |

## Values fixed inside kept rows (the row stays, the bad value is fixed or set to NULL)

| Rule | What it does | Values changed | Columns |
|---|---|---:|---|
| `V01_WHITESPACE` | leading/trailing/double spaces removed; spaces-only value -> NULL | 1 | street_name (1) |
| `V07_SPEED_ZERO` | posted_speed_limit 0 means 'not recorded' -> NULL | 7,953 | posted_speed_limit (7,953) |
| `V08_SPEED_INVALID` | posted_speed_limit not a multiple of 5 between 5 and 70 -> NULL | 830 | posted_speed_limit (830) |
| `V09_LANES_IMPLAUSIBLE` | lane_cnt above 12 -> NULL | 190 | lane_cnt (190) |
| `V11_COORDINATES_INVALID` | latitude/longitude 0 or outside Chicago -> both NULL | 75 | latitude/longitude (75) |
| `V13_POLICE_BEFORE_CRASH` | date_police_notified earlier than crash_date -> NULL | 1 | date_police_notified (1) |

## Filled values per column (kept rows): raw before vs clean after

| Column | Raw: non-empty | Clean: non-NULL | Set to NULL by cleaning | Added by cleaning |
|---|---:|---:|---:|---:|
| `crash_record_id` | 1,117,933 | 1,117,933 | 0 | 0 |
| `crash_date` | 1,117,933 | 1,117,933 | 0 | 0 |
| `crash_hour` | 1,117,933 | 1,117,933 | 0 | 0 |
| `weather_condition` | 1,117,933 | 1,117,933 | 0 | 0 |
| `lighting_condition` | 1,117,933 | 1,117,933 | 0 | 0 |
| `prim_contributory_cause` | 1,117,933 | 1,117,933 | 0 | 0 |
| `damage` | 1,117,933 | 1,117,933 | 0 | 0 |
| `injuries_total` | 1,115,532 | 1,115,532 | 0 | 0 |
| `posted_speed_limit` | 1,117,933 | 1,109,150 | 8,783 | 0 |
| `lane_cnt` | 199,050 | 198,860 | 190 | 0 |
| `num_units` | 1,117,933 | 1,117,933 | 0 | 0 |
| `hit_and_run_i` | 351,370 | 351,370 | 0 | 0 |
| `date_police_notified` | 1,117,933 | 1,117,932 | 1 | 0 |
| `street_direction` | 1,117,929 | 1,117,929 | 0 | 0 |
| `latitude` | 1,109,137 | 1,109,062 | 75 | 0 |
| `longitude` | 1,109,137 | 1,109,062 | 75 | 0 |
