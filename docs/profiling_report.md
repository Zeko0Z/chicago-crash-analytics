# Raw Data Profiling Report - `staging.crashes_raw`

> Generated automatically by `scripts/profiling.py` from the rows that are **actually loaded** in PostgreSQL. Read-only: the raw table was not modified.

- **Generated:** 2026-11-23T05:17:09+00:00
- **Rows profiled:** 1,115,837
- **Source file(s):** crashes_20261123T050910Z-1328e9.csv (1 file(s))
- **Loaded at (`_loaded_at`):** 2026-11-23 05:15:44.879752+00:00
- **Profiling time:** 69.1 s

## Key findings

1. Duplicates: 0 extra rows share a CRASH_RECORD_ID (0 ids); 0 rows are exact copies of another row.
2. 11 of 49 columns are at least 50% empty: workers_present_i 99.86%, dooring_i 99.68%, work_zone_type 99.6%, work_zone_i 99.47%, photos_taken_i 98.53%, statements_taken_i 97.56%, not_right_of_way_i 95.56%, crash_date_est_i 92.79%, lane_cnt 82.16%, intersection_related_i 77.08%, hit_and_run_i 68.58%.
3. Disguised missing values (UNKNOWN / OTHER / UNABLE TO DETERMINE / NOT APPLICABLE): sec_contributory_cause 77.36%, prim_contributory_cause 44.73%, road_defect 21.11%, roadway_surface_cond 10.22%, device_condition 8.51%, weather_condition 6.58%, traffic_control_device 5.54%, lighting_condition 5.09%.
4. Non-numeric or badly formatted values in typed columns: none.
5. Invalid dates: none.
6. R05 Speed limit not a multiple of 5 (likely typing error) (posted_speed_limit): 827 row(s) (0.07%) [WARN].
7. R07 More than 12 lanes (not realistic) (lane_cnt): 190 row(s) (0.02%) [WARN].
8. R10 Coordinate is 0 (placeholder for unknown location) (latitude, longitude): 75 row(s) (<0.01%) [WARN].
9. R04 Speed limit above 70 mph (city streets) (posted_speed_limit): 66 row(s) (<0.01%) [WARN].
10. D03 Police notified BEFORE the crash happened (date_police_notified): 1 row(s) (<0.01%) [WARN].

## 1. Missing values per column

`null` = empty field in the CSV (stored as NULL). `blank` = only spaces. `unknown-like` = UNKNOWN / OTHER / UNABLE TO DETERMINE / NOT APPLICABLE (categorical columns only).

| # | Column | Expected type | Missing | Missing % | Unknown-like % | Distinct | Max length |
|---:|---|---|---:|---:|---:|---:|---:|
| 1 | `crash_record_id` | text | 0 | 0.0 |  | 1,115,837 | 128 |
| 2 | `crash_date_est_i` | flag Y/N | 1,035,368 | 92.79 |  | 2 | 1 |
| 3 | `crash_date` | timestamp | 0 | 0.0 |  | 740,350 | 22 |
| 4 | `posted_speed_limit` | integer | 0 | 0.0 |  | 48 | 2 |
| 5 | `traffic_control_device` | category | 0 | 0.0 | 5.54 | 19 | 24 |
| 6 | `device_condition` | category | 0 | 0.0 | 8.51 | 8 | 24 |
| 7 | `weather_condition` | category | 0 | 0.0 | 6.58 | 12 | 24 |
| 8 | `lighting_condition` | category | 0 | 0.0 | 5.09 | 6 | 22 |
| 9 | `first_crash_type` | category | 0 | 0.0 | 0.0 | 18 | 28 |
| 10 | `trafficway_type` | category | 0 | 0.0 | 3.89 | 20 | 31 |
| 11 | `lane_cnt` | integer | 916,787 | 82.16 |  | 41 | 7 |
| 12 | `alignment` | category | 0 | 0.0 | 0.0 | 6 | 21 |
| 13 | `roadway_surface_cond` | category | 0 | 0.0 | 10.22 | 7 | 15 |
| 14 | `road_defect` | category | 0 | 0.0 | 21.11 | 7 | 17 |
| 15 | `report_type` | category | 38,515 | 3.45 | 0.0 | 3 | 26 |
| 16 | `crash_type` | category | 0 | 0.0 | 0.0 | 2 | 32 |
| 17 | `intersection_related_i` | flag Y/N | 860,037 | 77.08 |  | 2 | 1 |
| 18 | `not_right_of_way_i` | flag Y/N | 1,066,306 | 95.56 |  | 2 | 1 |
| 19 | `hit_and_run_i` | flag Y/N | 765,188 | 68.58 |  | 2 | 1 |
| 20 | `damage` | category | 0 | 0.0 | 0.0 | 3 | 13 |
| 21 | `date_police_notified` | timestamp | 0 | 0.0 |  | 843,992 | 22 |
| 22 | `prim_contributory_cause` | category | 0 | 0.0 | 44.73 | 40 | 80 |
| 23 | `sec_contributory_cause` | category | 0 | 0.0 | 77.36 | 40 | 80 |
| 24 | `street_no` | integer | 0 | 0.0 |  | 12,089 | 6 |
| 25 | `street_direction` | category | 4 | 0.0 | 0.0 | 4 | 1 |
| 26 | `street_name` | text | 1 | 0.0 |  | 1,680 | 31 |
| 27 | `beat_of_occurrence` | integer | 5 | 0.0 |  | 278 | 4 |
| 28 | `photos_taken_i` | flag Y/N | 1,099,482 | 98.53 |  | 2 | 1 |
| 29 | `statements_taken_i` | flag Y/N | 1,088,587 | 97.56 |  | 2 | 1 |
| 30 | `dooring_i` | flag Y/N | 1,112,246 | 99.68 |  | 2 | 1 |
| 31 | `work_zone_i` | flag Y/N | 1,109,913 | 99.47 |  | 2 | 1 |
| 32 | `work_zone_type` | category | 1,111,357 | 99.6 | 0.06 | 4 | 12 |
| 33 | `workers_present_i` | flag Y/N | 1,114,312 | 99.86 |  | 2 | 1 |
| 34 | `num_units` | integer | 0 | 0.0 |  | 17 | 2 |
| 35 | `most_severe_injury` | category | 2,410 | 0.22 | 0.0 | 5 | 24 |
| 36 | `injuries_total` | integer | 2,394 | 0.21 |  | 21 | 2 |
| 37 | `injuries_fatal` | integer | 2,394 | 0.21 |  | 5 | 1 |
| 38 | `injuries_incapacitating` | integer | 2,394 | 0.21 |  | 10 | 2 |
| 39 | `injuries_non_incapacitating` | integer | 2,394 | 0.21 |  | 20 | 2 |
| 40 | `injuries_reported_not_evident` | integer | 2,394 | 0.21 |  | 14 | 2 |
| 41 | `injuries_no_indication` | integer | 2,394 | 0.21 |  | 51 | 2 |
| 42 | `injuries_unknown` | integer | 2,394 | 0.21 |  | 1 | 1 |
| 43 | `crash_hour` | integer | 0 | 0.0 |  | 24 | 2 |
| 44 | `crash_day_of_week` | integer | 0 | 0.0 |  | 7 | 1 |
| 45 | `crash_month` | integer | 0 | 0.0 |  | 12 | 2 |
| 46 | `idot_control_no` | text | 2,812 | 0.25 |  | 1,112,988 | 10 |
| 47 | `latitude` | decimal | 8,761 | 0.79 |  | 365,484 | 13 |
| 48 | `longitude` | decimal | 8,761 | 0.79 |  | 365,478 | 14 |
| 49 | `location` | point | 8,761 | 0.79 |  | 365,515 | 40 |

## 2-3. Duplicates

| Check | Result |
|---|---:|
| Exact duplicate records (all 49 columns equal) - extra rows | 0 |
| Groups of exact duplicates | 0 |
| CRASH_RECORD_ID values that appear more than once | 0 |
| Extra rows caused by repeated CRASH_RECORD_ID | 0 |
| Repeated ids whose rows have different values | 0 |
| Rows with no CRASH_RECORD_ID | 0 |

## 4. Unexpected categorical values

### Y/N indicator columns

| Column | Y | N | Missing | Missing % | Other values |
|---|---:|---:|---:|---:|---|
| `crash_date_est_i` | 70,348 | 10,121 | 1,035,368 | 92.79 | 0 |
| `intersection_related_i` | 243,545 | 12,255 | 860,037 | 77.08 | 0 |
| `not_right_of_way_i` | 44,943 | 4,588 | 1,066,306 | 95.56 | 0 |
| `hit_and_run_i` | 335,508 | 15,141 | 765,188 | 68.58 | 0 |
| `photos_taken_i` | 12,346 | 4,009 | 1,099,482 | 98.53 | 0 |
| `statements_taken_i` | 22,503 | 4,747 | 1,088,587 | 97.56 | 0 |
| `dooring_i` | 2,433 | 1,158 | 1,112,246 | 99.68 | 0 |
| `work_zone_i` | 4,480 | 1,444 | 1,109,913 | 99.47 | 0 |
| `workers_present_i` | 1,350 | 175 | 1,114,312 | 99.86 | 0 |

### Label checks

| Rule | Column | Check | Failing rows | Examples |
|---|---|---|---:|---|
| V01 | `damage` | Damage label outside the 3 known bands | 0 |  |
| V02 | `weather_condition` | Weather label outside the 12 labels verified in Phase 1 | 0 |  |
| V03 | `crash_type` | Crash type outside the 2 known labels | 0 |  |
| V04 | `street_direction` | Street direction other than N, S, E, W | 0 |  |
| V05 | `crash_record_id` | crash_record_id is not a 128-character lowercase hex id | 0 |  |
| V06 | `location` | LOCATION is not in the form POINT (longitude latitude) | 0 |  |

### Most frequent values (top 5)

| Column | Distinct | Top values (share of all rows) |
|---|---:|---|
| `traffic_control_device` | 19 | NO CONTROLS 56.05%, TRAFFIC SIGNAL 27.67%, STOP SIGN/FLASHER 9.92%, UNKNOWN 4.85%, OTHER 0.69% |
| `device_condition` | 8 | NO CONTROLS 56.82%, FUNCTIONING PROPERLY 33.93%, UNKNOWN 7.76%, OTHER 0.74%, FUNCTIONING IMPROPERLY 0.43% |
| `weather_condition` | 12 | CLEAR 78.52%, RAIN 8.27%, UNKNOWN 6.26%, SNOW 3.15%, CLOUDY/OVERCAST 2.92% |
| `lighting_condition` | 6 | DAYLIGHT 64.17%, DARKNESS, LIGHTED ROAD 21.68%, UNKNOWN 5.09%, DARKNESS 4.61%, DUSK 2.8% |
| `first_crash_type` | 18 | PARKED MOTOR VEHICLE 23.01%, REAR END 21.63%, SIDESWIPE SAME DIRECTION 15.69%, TURNING 14.49%, ANGLE 10.79% |
| `trafficway_type` | 20 | NOT DIVIDED 42.53%, DIVIDED - W/MEDIAN (NOT RAISED) 15.44%, ONE-WAY 12.44%, FOUR WAY 7.95%, PARKING LOT 6.73% |
| `alignment` | 6 | STRAIGHT AND LEVEL 97.76%, STRAIGHT ON GRADE 1.16%, CURVE, LEVEL 0.67%, STRAIGHT ON HILLCREST 0.23%, CURVE ON GRADE 0.14% |
| `roadway_surface_cond` | 7 | DRY 73.45%, WET 12.5%, UNKNOWN 9.96%, SNOW OR SLUSH 3.11%, ICE 0.69% |
| `road_defect` | 7 | NO DEFECTS 77.61%, UNKNOWN 20.59%, RUT, HOLES 0.62%, OTHER 0.52%, WORN SURFACE 0.43% |
| `report_type` | 3 | NOT ON SCENE (DESK REPORT) 53.79%, ON SCENE 42.74%, (empty) 3.45%, AMENDED 0.02% |
| `crash_type` | 2 | NO INJURY / DRIVE AWAY 72.8%, INJURY AND / OR TOW DUE TO CRASH 27.2% |
| `damage` | 3 | OVER $1,500 64.9%, $501 - $1,500 24.27%, $500 OR LESS 10.83% |
| `prim_contributory_cause` | 40 | UNABLE TO DETERMINE 39.57%, FAILING TO YIELD RIGHT-OF-WAY 11.19%, FOLLOWING TOO CLOSELY 9.48%, NOT APPLICABLE 5.16%, IMPROPER OVERTAKING/PASSING 5.09% |
| `sec_contributory_cause` | 40 | NOT APPLICABLE 41.61%, UNABLE TO DETERMINE 35.75%, FAILING TO REDUCE SPEED TO AVOID CRASH 3.57%, FAILING TO YIELD RIGHT-OF-WAY 3.34%, DRIVING SKILLS/KNOWLEDGE/EXPERIENCE 3.15% |
| `street_direction` | 4 | W 35.99%, S 33.16%, N 24.14%, E 6.71%, (empty) 0.0% |
| `work_zone_type` | 4 | (empty) 99.6%, CONSTRUCTION 0.28%, UNKNOWN 0.06%, MAINTENANCE 0.04%, UTILITY 0.02% |
| `most_severe_injury` | 5 | NO INDICATION OF INJURY 85.22%, NONINCAPACITATING INJURY 8.08%, REPORTED, NOT EVIDENT 4.77%, INCAPACITATING INJURY 1.61%, (empty) 0.22% |

## 5-7. Data types, numbers and dates

Raw columns are TEXT on purpose. This table counts values that would **fail** a cast to the expected type in Phase 3.

| Column | Expected type | Non-empty values | Not matching | Examples |
|---|---|---:|---:|---|
| `posted_speed_limit` | integer | 1,115,837 | 0 |  |
| `lane_cnt` | integer | 199,050 | 0 |  |
| `street_no` | integer | 1,115,837 | 0 |  |
| `beat_of_occurrence` | integer | 1,115,832 | 0 |  |
| `num_units` | integer | 1,115,837 | 0 |  |
| `injuries_total` | integer | 1,113,443 | 0 |  |
| `injuries_fatal` | integer | 1,113,443 | 0 |  |
| `injuries_incapacitating` | integer | 1,113,443 | 0 |  |
| `injuries_non_incapacitating` | integer | 1,113,443 | 0 |  |
| `injuries_reported_not_evident` | integer | 1,113,443 | 0 |  |
| `injuries_no_indication` | integer | 1,113,443 | 0 |  |
| `injuries_unknown` | integer | 1,113,443 | 0 |  |
| `crash_hour` | integer | 1,115,837 | 0 |  |
| `crash_day_of_week` | integer | 1,115,837 | 0 |  |
| `crash_month` | integer | 1,115,837 | 0 |  |
| `latitude` | decimal | 1,107,076 | 0 |  |
| `longitude` | decimal | 1,107,076 | 0 |  |
| `location` | point | 1,107,076 | 0 |  |

| Date column | `MM/DD/YYYY HH:MI:SS AM` | ISO 8601 | Other format | Impossible date | Earliest valid | Latest valid |
|---|---:|---:|---:|---:|---|---|
| `crash_date` | 1,115,837 | 0 | 0 | 0 | 2013-03-03 16:48:00 | 2026-11-22 00:48:00 |
| `date_police_notified` | 1,115,837 | 0 | 0 | 0 | 2013-06-01 20:31:00 | 2026-11-22 01:10:00 |

| Numeric column | Minimum | Maximum |
|---|---:|---:|
| `posted_speed_limit` | 0 | 99 |
| `lane_cnt` | 0 | 1191625 |
| `num_units` | 1 | 18 |
| `injuries_total` | 0 | 21 |
| `latitude` | 0 | 42.0227798611 |
| `longitude` | -87.9396778197 | 0 |

## 8. Out-of-range, date and consistency rules

| Rule | Severity | Column | Check | Failing rows | % of rows | Examples |
|---|---|---|---|---:|---:|---|
| R01 | ERROR | `crash_hour` | Hour outside 0-23 | 0 | 0 |  |
| R02 | ERROR | `crash_day_of_week` | Day of week outside 1-7 (1 = Sunday) | 0 | 0 |  |
| R03 | ERROR | `crash_month` | Month outside 1-12 | 0 | 0 |  |
| R04 | WARN | `posted_speed_limit` | Speed limit above 70 mph (city streets) | 66 | <0.01 | `99` x66 |
| R05 | WARN | `posted_speed_limit` | Speed limit not a multiple of 5 (likely typing error) | 827 | 0.07 | `3` x258; `39` x110; `9` x97; `99` x66; `1` x45 |
| R06 | INFO | `posted_speed_limit` | Speed limit recorded as 0 | 7,950 | 0.71 | `0` x7,950 |
| R07 | WARN | `lane_cnt` | More than 12 lanes (not realistic) | 190 | 0.02 | `99` x108; `20` x15; `22` x13; `16` x7; `15` x7 |
| R08 | WARN | `num_units` | Crash with 0 units involved | 0 | 0 |  |
| R09 | ERROR | `injuries_*` | Negative injury count | 0 | 0 |  |
| R10 | WARN | `latitude, longitude` | Coordinate is 0 (placeholder for unknown location) | 75 | <0.01 | `0, 0` x75 |
| R11 | WARN | `latitude, longitude` | Coordinates outside the Chicago area | 0 | 0 |  |
| D01 | ERROR | `crash_date` | Crash date in the future | 0 | 0 |  |
| D02 | INFO | `crash_date` | Before Sept 2017 (citywide coverage not complete yet) | 99,242 | 8.89 | `08/25/2017` x299; `07/21/2017` x282; `08/01/2017` x281; `08/18/2017` x277; `08/12/2017` x276 |
| D03 | WARN | `date_police_notified` | Police notified BEFORE the crash happened | 1 | <0.01 | `03/11/2018 03:58:00 AM -> 03/11/2018 03:01:00 AM` x1 |
| D04 | INFO | `date_police_notified` | Police notified more than 1 year after the crash | 77 | <0.01 | `01/30/2020 10:50:00 PM -> 01/30/2021 10:59:00 PM` x1; `07/15/2021 07:00:00 PM -> 08/31/2022 11:25:00 AM` x1; `01/03/2015 09:15:00 AM -> 03/03/2026 09:24:00 AM` x1; `08/07/2017 11:00:00 PM -> 08/08/2018 03:30:00 PM` x1; `05/31/2018 11:51:00 PM -> 06/01/2019 12:01:00 AM` x1 |
| C01 | WARN | `crash_hour` | crash_hour does not match crash_date | 0 | 0 |  |
| C02 | WARN | `crash_month` | crash_month does not match crash_date | 0 | 0 |  |
| C03 | WARN | `crash_day_of_week` | crash_day_of_week does not match crash_date | 0 | 0 |  |
| C04 | WARN | `injuries_total` | injuries_total is not the sum of its four parts | 0 | 0 |  |

## Method

- All numbers come from SQL queries on `staging.crashes_raw` (see `scripts/profiling.py`).
- Values are cast only inside the queries (`CASE WHEN value ~ pattern THEN value::numeric END`), so a bad value is counted instead of stopping the query. PostgreSQL 16 `pg_input_is_valid()` detects impossible dates such as 02/30/2020.
- Severity: ERROR = must be fixed or excluded in Phase 3; WARN = suspicious, decide a rule in Phase 3; INFO = fact to know.
- Query time per step (s): {'overview': 1.0, 'missing values per column': 2.4, 'distinct values per column': 16.8, 'duplicate records and CRASH_RECORD_ID': 8.7, 'Y/N indicator columns': 0.3, 'categorical value distributions': 1.8, 'data types, numeric and date formats': 8.9, 'out-of-range, consistency and label rules': 29.1}
