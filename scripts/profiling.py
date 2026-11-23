"""PROFILE: read-only data profiling of staging.crashes_raw.

Profiling = measuring the raw data before we clean it, so Phase 3 knows what
to fix. Every query here is a SELECT; the raw table is never modified.

What is measured (all computed by PostgreSQL on the loaded rows):
  1. missing values per column (NULL, blank, and "disguised" labels such as UNKNOWN)
  2. fully duplicated records
  3. duplicated CRASH_RECORD_ID values
  4. invalid / unexpected categorical values (labels outside the expected set)
  5. unexpected data types (text in numeric columns, badly formatted points)
  6. invalid dates (unparseable, impossible calendar dates, future dates)
  7. invalid numeric values (non-numeric text)
  8. out-of-range values and internal inconsistencies

Outputs: docs/profiling_report.md (human readable), docs/profiling_report.json
(all numbers), and a short summary block inside docs/phase2_notes.md.

The profiler only needs a function ``run_query(sql) -> list[dict]``. In the
pipeline that function uses psycopg; any PostgreSQL client could provide it.
PostgreSQL 16+ is required (pg_input_is_valid).
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .columns import (
    CATEGORICAL_COLUMNS,
    DECIMAL_COLUMNS,
    FLAG_COLUMNS,
    INTEGER_COLUMNS,
    STAGING_SOURCE_COLUMNS,
    TIMESTAMP_COLUMNS,
    expected_type,
)

log = logging.getLogger("profiling")

QueryFn = Callable[[str], list[dict[str, Any]]]
TABLE = "staging.crashes_raw"

# --------------------------------------------------------------------------
# Patterns (PostgreSQL POSIX regular expressions)
# --------------------------------------------------------------------------
RE_INT = r"^-?[0-9]+$"
RE_DEC = r"^-?[0-9]+(\.[0-9]+)?$"
RE_TS_MDY = r"^[0-9]{2}/[0-9]{2}/[0-9]{4} [0-9]{2}:[0-9]{2}:[0-9]{2} (AM|PM)$"  # CSV export format
RE_TS_ISO = r"^[0-9]{4}-[0-9]{2}-[0-9]{2}([T ][0-9]{2}:[0-9]{2}(:[0-9]{2}(\.[0-9]+)?)?)?$"  # JSON API format
RE_POINT = r"^POINT \(-?[0-9]+(\.[0-9]+)? -?[0-9]+(\.[0-9]+)?\)$"
RE_CRASH_ID = r"^[0-9a-f]{128}$"

# Labels that mean "no real value" although the field is not empty.
UNKNOWN_LIKE = ("UNKNOWN", "OTHER", "UNABLE TO DETERMINE", "NOT APPLICABLE")

# Expected label sets (from Phase 1: seeded in schema.sql / verified with the API).
DAMAGE_LABELS = ("$500 OR LESS", "$501 - $1,500", "OVER $1,500")
WEATHER_LABELS = (
    "CLEAR", "RAIN", "UNKNOWN", "SNOW", "CLOUDY/OVERCAST", "OTHER", "FREEZING RAIN/DRIZZLE",
    "FOG/SMOKE/HAZE", "SLEET/HAIL", "BLOWING SNOW", "SEVERE CROSS WIND GATE", "BLOWING SAND, SOIL, DIRT",
)
CRASH_TYPE_LABELS = ("INJURY AND / OR TOW DUE TO CRASH", "NO INJURY / DRIVE AWAY")
STREET_DIRECTIONS = ("N", "S", "E", "W")

# Approximate Chicago bounding box (same as Phase 1 quality check B09).
LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = 41.6, 42.1, -88.0, -87.5

INJURY_COLUMNS = tuple(c for c in INTEGER_COLUMNS if c.startswith("injuries_"))


def lit(value: str) -> str:
    """SQL string literal for one of OUR constants (never user input)."""
    return "'" + value.replace("'", "''") + "'"


def lit_list(values: tuple[str, ...]) -> str:
    return "(" + ", ".join(lit(v) for v in values) + ")"


def alias(*parts: str) -> str:
    """Quoted column alias such as "lane_cnt|null"."""
    return '"' + "|".join(parts) + '"'


# --------------------------------------------------------------------------
# Rules: one boolean test per row. A row that matches the predicate FAILS.
# Predicates run on the CTE "typed" (raw columns + safely cast copies).
# --------------------------------------------------------------------------
@dataclass(frozen=True)
class Rule:
    rule_id: str
    category: str  # range | date | consistency | domain
    column: str
    predicate: str
    sample: str  # SQL expression shown as an example of failing values
    severity: str  # ERROR / WARN / INFO
    description: str


def _typed_cte() -> str:
    """Raw columns plus cast versions; a value that cannot be cast becomes NULL (never an error)."""
    casts = []
    for col in INTEGER_COLUMNS:
        casts.append(f"CASE WHEN {col} ~ {lit(RE_INT)} THEN {col}::numeric END AS n_{col}")
    for col in DECIMAL_COLUMNS:
        casts.append(f"CASE WHEN {col} ~ {lit(RE_DEC)} THEN {col}::numeric END AS n_{col}")
    for col in TIMESTAMP_COLUMNS:
        casts.append(
            f"CASE WHEN ({col} ~ {lit(RE_TS_MDY)} OR {col} ~ {lit(RE_TS_ISO)}) "
            f"AND pg_input_is_valid({col}, 'timestamp') THEN {col}::timestamp END AS ts_{col}"
        )
    return "typed AS (\n  SELECT r.*,\n    " + ",\n    ".join(casts) + f"\n  FROM {TABLE} r\n)"


def build_rules() -> list[Rule]:
    rules: list[Rule] = []

    def add(*args: str) -> None:
        rules.append(Rule(*args))

    # --- out-of-range values ------------------------------------------------
    add("R01", "range", "crash_hour", "n_crash_hour NOT BETWEEN 0 AND 23", "crash_hour", "ERROR",
        "Hour outside 0-23")
    add("R02", "range", "crash_day_of_week", "n_crash_day_of_week NOT BETWEEN 1 AND 7", "crash_day_of_week",
        "ERROR", "Day of week outside 1-7 (1 = Sunday)")
    add("R03", "range", "crash_month", "n_crash_month NOT BETWEEN 1 AND 12", "crash_month", "ERROR",
        "Month outside 1-12")
    add("R04", "range", "posted_speed_limit", "n_posted_speed_limit > 70", "posted_speed_limit", "WARN",
        "Speed limit above 70 mph (city streets)")
    add("R05", "range", "posted_speed_limit", "mod(n_posted_speed_limit, 5) <> 0", "posted_speed_limit", "WARN",
        "Speed limit not a multiple of 5 (likely typing error)")
    add("R06", "range", "posted_speed_limit", "n_posted_speed_limit = 0", "posted_speed_limit", "INFO",
        "Speed limit recorded as 0")
    add("R07", "range", "lane_cnt", "n_lane_cnt > 12", "lane_cnt", "WARN",
        "More than 12 lanes (not realistic)")
    add("R08", "range", "num_units", "n_num_units = 0", "num_units", "WARN", "Crash with 0 units involved")
    add("R09", "range", "injuries_*", " OR ".join(f"n_{c} < 0" for c in INJURY_COLUMNS),
        "injuries_total", "ERROR", "Negative injury count")
    add("R10", "range", "latitude, longitude", "n_latitude = 0 OR n_longitude = 0",
        "latitude || ', ' || longitude", "WARN", "Coordinate is 0 (placeholder for unknown location)")
    add("R11", "range", "latitude, longitude",
        f"n_latitude <> 0 AND n_longitude <> 0 AND NOT (n_latitude BETWEEN {LAT_MIN} AND {LAT_MAX} "
        f"AND n_longitude BETWEEN {LON_MIN} AND {LON_MAX})",
        "latitude || ', ' || longitude", "WARN", "Coordinates outside the Chicago area")

    # --- dates -----------------------------------------------------------------
    add("D01", "date", "crash_date", "ts_crash_date > localtimestamp", "crash_date", "ERROR",
        "Crash date in the future")
    add("D02", "date", "crash_date", "ts_crash_date < TIMESTAMP '2017-09-01'", "left(crash_date, 10)", "INFO",
        "Before Sept 2017 (citywide coverage not complete yet)")
    add("D03", "date", "date_police_notified", "ts_date_police_notified < ts_crash_date",
        "crash_date || ' -> ' || date_police_notified", "WARN", "Police notified BEFORE the crash happened")
    add("D04", "date", "date_police_notified", "ts_date_police_notified > ts_crash_date + INTERVAL '365 days'",
        "crash_date || ' -> ' || date_police_notified", "INFO", "Police notified more than 1 year after the crash")

    # --- consistency between columns -----------------------------------------------
    add("C01", "consistency", "crash_hour", "n_crash_hour <> EXTRACT(HOUR FROM ts_crash_date)",
        "crash_date || ' / hour=' || crash_hour", "WARN", "crash_hour does not match crash_date")
    add("C02", "consistency", "crash_month", "n_crash_month <> EXTRACT(MONTH FROM ts_crash_date)",
        "crash_date || ' / month=' || crash_month", "WARN", "crash_month does not match crash_date")
    add("C03", "consistency", "crash_day_of_week", "n_crash_day_of_week <> EXTRACT(DOW FROM ts_crash_date) + 1",
        "crash_date || ' / dow=' || crash_day_of_week", "WARN", "crash_day_of_week does not match crash_date")
    add("C04", "consistency", "injuries_total",
        "n_injuries_total <> COALESCE(n_injuries_fatal, 0) + COALESCE(n_injuries_incapacitating, 0) "
        "+ COALESCE(n_injuries_non_incapacitating, 0) + COALESCE(n_injuries_reported_not_evident, 0)",
        "injuries_total", "WARN", "injuries_total is not the sum of its four parts")

    # --- unexpected categorical values / formats ------------------------------------
    add("V01", "domain", "damage", f"damage NOT IN {lit_list(DAMAGE_LABELS)}", "damage", "ERROR",
        "Damage label outside the 3 known bands")
    add("V02", "domain", "weather_condition", f"weather_condition NOT IN {lit_list(WEATHER_LABELS)}",
        "weather_condition", "WARN", "Weather label outside the 12 labels verified in Phase 1")
    add("V03", "domain", "crash_type", f"crash_type NOT IN {lit_list(CRASH_TYPE_LABELS)}", "crash_type", "WARN",
        "Crash type outside the 2 known labels")
    add("V04", "domain", "street_direction", f"street_direction NOT IN {lit_list(STREET_DIRECTIONS)}",
        "street_direction", "WARN", "Street direction other than N, S, E, W")
    add("V05", "domain", "crash_record_id", f"crash_record_id !~ {lit(RE_CRASH_ID)}", "length(crash_record_id)::text",
        "WARN", "crash_record_id is not a 128-character lowercase hex id")
    add("V06", "domain", "location", f"location !~ {lit(RE_POINT)}", "location", "WARN",
        "LOCATION is not in the form POINT (longitude latitude)")
    return rules


RULES = build_rules()


# --------------------------------------------------------------------------
# SQL builders (pure functions - easy to test and to read)
# --------------------------------------------------------------------------
def sql_overview() -> str:
    return f"""
SELECT count(*) AS total_rows,
       count(DISTINCT _source_file) AS source_files,
       min(_source_file) AS first_source_file,
       max(_source_file) AS last_source_file,
       min(_loaded_at) AS first_loaded_at,
       max(_loaded_at) AS last_loaded_at
FROM {TABLE}"""


def sql_column_stats() -> str:
    parts = []
    for col in STAGING_SOURCE_COLUMNS:
        parts.append(f"count({col}) AS {alias(col, 'non_null')}")
        parts.append(f"count(*) FILTER (WHERE {col} IS NOT NULL AND btrim({col}) = '') AS {alias(col, 'blank')}")
        parts.append(f"max(length({col})) AS {alias(col, 'max_len')}")
        if col in CATEGORICAL_COLUMNS:
            parts.append(f"count(*) FILTER (WHERE {col} IN {lit_list(UNKNOWN_LIKE)}) AS {alias(col, 'unknown_like')}")
    return "SELECT count(*) AS total_rows,\n  " + ",\n  ".join(parts) + f"\nFROM {TABLE}"


def sql_distinct_counts() -> str:
    parts = [f"count(DISTINCT {col}) AS {alias(col)}" for col in STAGING_SOURCE_COLUMNS]
    return "SELECT\n  " + ",\n  ".join(parts) + f"\nFROM {TABLE}"


def _row_hash() -> str:
    # md5 of the whole record (49 source columns; metadata excluded). NULL and '' hash differently.
    return f"md5(ROW({', '.join(STAGING_SOURCE_COLUMNS)})::text)"


def sql_duplicates() -> str:
    return f"""
WITH h AS (
  SELECT crash_record_id, {_row_hash()} AS row_hash FROM {TABLE}
),
full_dups AS (
  SELECT row_hash, count(*) AS n FROM h GROUP BY row_hash HAVING count(*) > 1
),
id_dups AS (
  SELECT crash_record_id, count(*) AS n, count(DISTINCT row_hash) AS versions
  FROM h WHERE crash_record_id IS NOT NULL
  GROUP BY crash_record_id HAVING count(*) > 1
)
SELECT
  (SELECT count(*) FROM full_dups)                      AS full_row_duplicate_groups,
  (SELECT COALESCE(sum(n - 1), 0) FROM full_dups)       AS full_row_extra_rows,
  (SELECT count(*) FROM id_dups)                        AS duplicate_id_values,
  (SELECT COALESCE(sum(n - 1), 0) FROM id_dups)         AS duplicate_id_extra_rows,
  (SELECT count(*) FROM id_dups WHERE versions > 1)     AS duplicate_ids_with_different_values,
  (SELECT count(*) FROM h WHERE crash_record_id IS NULL) AS null_crash_record_ids"""


def sql_duplicate_id_samples(limit: int = 5) -> str:
    return f"""
SELECT crash_record_id, count(*) AS copies
FROM {TABLE}
WHERE crash_record_id IS NOT NULL
GROUP BY crash_record_id
HAVING count(*) > 1
ORDER BY copies DESC, crash_record_id
LIMIT {limit}"""


def sql_flags() -> str:
    parts = []
    for col in FLAG_COLUMNS:
        parts.append(f"count(*) FILTER (WHERE {col} = 'Y') AS {alias(col, 'Y')}")
        parts.append(f"count(*) FILTER (WHERE {col} = 'N') AS {alias(col, 'N')}")
        parts.append(f"count(*) FILTER (WHERE {col} IS NULL) AS {alias(col, 'missing')}")
        parts.append(f"count(*) FILTER (WHERE {col} IS NOT NULL AND {col} NOT IN ('Y', 'N')) AS {alias(col, 'other')}")
    return "SELECT\n  " + ",\n  ".join(parts) + f"\nFROM {TABLE}"


def sql_flag_other_values(col: str, limit: int = 5) -> str:
    return f"""
SELECT {col} AS value, count(*) AS n FROM {TABLE}
WHERE {col} IS NOT NULL AND {col} NOT IN ('Y', 'N')
GROUP BY {col} ORDER BY n DESC LIMIT {limit}"""


def sql_top_values(col: str, limit: int = 10) -> str:
    return f"""
SELECT {col} AS value, count(*) AS n FROM {TABLE}
GROUP BY {col} ORDER BY n DESC, {col} NULLS LAST LIMIT {limit}"""


def sql_types() -> str:
    """For every typed column: how many non-empty values do NOT look like the expected type."""
    parts = []
    for col in INTEGER_COLUMNS:
        parts.append(f"count(*) FILTER (WHERE {col} IS NOT NULL AND {col} !~ {lit(RE_INT)}) AS {alias(col, 'bad')}")
    for col in DECIMAL_COLUMNS:
        parts.append(f"count(*) FILTER (WHERE {col} IS NOT NULL AND {col} !~ {lit(RE_DEC)}) AS {alias(col, 'bad')}")
    parts.append(f"count(*) FILTER (WHERE location IS NOT NULL AND location !~ {lit(RE_POINT)}) "
                 f"AS {alias('location', 'bad')}")
    for col in TIMESTAMP_COLUMNS:
        parts.append(f"count(*) FILTER (WHERE {col} ~ {lit(RE_TS_MDY)}) AS {alias(col, 'fmt_mdy')}")
        parts.append(f"count(*) FILTER (WHERE {col} ~ {lit(RE_TS_ISO)}) AS {alias(col, 'fmt_iso')}")
        parts.append(
            f"count(*) FILTER (WHERE {col} IS NOT NULL AND {col} !~ {lit(RE_TS_MDY)} AND {col} !~ {lit(RE_TS_ISO)}) "
            f"AS {alias(col, 'fmt_other')}"
        )
        parts.append(
            f"count(*) FILTER (WHERE ({col} ~ {lit(RE_TS_MDY)} OR {col} ~ {lit(RE_TS_ISO)}) "
            f"AND NOT pg_input_is_valid({col}, 'timestamp')) AS {alias(col, 'impossible')}"
        )
    return "SELECT\n  " + ",\n  ".join(parts) + f"\nFROM {TABLE}"


def sql_type_samples(col: str, limit: int = 5) -> str:
    if col in TIMESTAMP_COLUMNS:
        pred = (f"{col} IS NOT NULL AND NOT (({col} ~ {lit(RE_TS_MDY)} OR {col} ~ {lit(RE_TS_ISO)}) "
                f"AND pg_input_is_valid({col}, 'timestamp'))")
    elif col in INTEGER_COLUMNS:
        pred = f"{col} IS NOT NULL AND {col} !~ {lit(RE_INT)}"
    elif col in DECIMAL_COLUMNS:
        pred = f"{col} IS NOT NULL AND {col} !~ {lit(RE_DEC)}"
    else:
        pred = f"{col} IS NOT NULL AND {col} !~ {lit(RE_POINT)}"
    return (f"SELECT {col} AS value, count(*) AS n FROM {TABLE} WHERE {pred} "
            f"GROUP BY {col} ORDER BY n DESC LIMIT {limit}")


def sql_date_ranges() -> str:
    parts = []
    for col in TIMESTAMP_COLUMNS:
        parts.append(f"min(ts_{col}) AS {alias(col, 'min')}")
        parts.append(f"max(ts_{col}) AS {alias(col, 'max')}")
    for col in ("posted_speed_limit", "lane_cnt", "num_units", "injuries_total", "latitude", "longitude"):
        parts.append(f"min(n_{col}) AS {alias(col, 'min')}")
        parts.append(f"max(n_{col}) AS {alias(col, 'max')}")
    return "WITH " + _typed_cte() + "\nSELECT\n  " + ",\n  ".join(parts) + "\nFROM typed"


def sql_rules(rules: list[Rule] = RULES) -> str:
    parts = [f"count(*) FILTER (WHERE {r.predicate}) AS {alias(r.rule_id)}" for r in rules]
    return "WITH " + _typed_cte() + "\nSELECT\n  " + ",\n  ".join(parts) + "\nFROM typed"


def sql_rule_samples(rule: Rule, limit: int = 5) -> str:
    return (f"WITH {_typed_cte()}\nSELECT ({rule.sample})::text AS value, count(*) AS n FROM typed "
            f"WHERE {rule.predicate} GROUP BY 1 ORDER BY n DESC LIMIT {limit}")


# --------------------------------------------------------------------------
# Running the profile
# --------------------------------------------------------------------------
def _num(value: Any) -> Any:
    """Make numbers/timestamps JSON friendly (Decimal -> int/float, datetime -> text)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    try:
        as_float = float(value)
        return int(as_float) if as_float.is_integer() else as_float
    except (TypeError, ValueError):
        return str(value)


def _samples(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Example values exactly as stored (text), with how often they occur."""
    return [{"value": None if r["value"] is None else str(r["value"]), "n": int(r["n"])} for r in rows]


def _pct(part: int, total: int) -> float:
    return round(100.0 * part / total, 2) if total else 0.0


def _pct_text(part: int, total: int) -> str:
    """Readable percentage: tiny shares show as <0.01 instead of 0.0."""
    if not total or not part:
        return "0"
    value = 100.0 * part / total
    return "<0.01" if value < 0.01 else f"{value:.2f}"


class _Timer:
    def __init__(self, label: str, timings: dict[str, float]):
        self.label, self.timings = label, timings

    def __enter__(self) -> None:
        log.info("Profiling: %s ...", self.label)
        self.t0 = time.monotonic()

    def __exit__(self, *exc: object) -> None:
        self.timings[self.label] = round(time.monotonic() - self.t0, 1)


def run_profile(run_query: QueryFn, max_rule_samples: int = 15) -> dict[str, Any]:
    """Run every profiling query and return the results as one dictionary."""
    timings: dict[str, float] = {}
    t_start = time.monotonic()

    # Session settings: read MM/DD/YYYY dates correctly; more memory for big sorts.
    run_query("SET datestyle TO 'ISO, MDY'")
    run_query("SET work_mem TO '64MB'")

    with _Timer("overview", timings):
        overview = {k: _num(v) for k, v in run_query(sql_overview())[0].items()}
    total = int(overview["total_rows"] or 0)
    profile: dict[str, Any] = {
        "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "table": TABLE,
        "overview": overview,
    }
    if total == 0:
        log.warning("staging.crashes_raw is empty - nothing to profile. Run the load first.")
        profile["empty"] = True
        profile["timings_seconds"] = timings
        return profile

    # 1. Missing values per column ------------------------------------------------
    with _Timer("missing values per column", timings):
        stats = run_query(sql_column_stats())[0]
    with _Timer("distinct values per column", timings):
        distinct = run_query(sql_distinct_counts())[0]
    columns = []
    for col in STAGING_SOURCE_COLUMNS:
        non_null = int(stats[f"{col}|non_null"])
        nulls = total - non_null
        blank = int(stats[f"{col}|blank"])
        unknown_like = int(stats.get(f"{col}|unknown_like") or 0)
        columns.append({
            "column": col,
            "expected_type": expected_type(col),
            "null": nulls,
            "blank": blank,
            "missing": nulls + blank,
            "missing_pct": _pct(nulls + blank, total),
            "unknown_like": unknown_like,
            "unknown_like_pct": _pct(unknown_like, total),
            "distinct": int(distinct[col]),
            "max_length": _num(stats[f"{col}|max_len"]),
        })
    profile["columns"] = columns

    # 2 + 3. Duplicates -------------------------------------------------------------
    with _Timer("duplicate records and CRASH_RECORD_ID", timings):
        dups = {k: int(v) for k, v in run_query(sql_duplicates())[0].items()}
        dups["sample_duplicate_ids"] = (
            [{"crash_record_id": r["crash_record_id"], "copies": int(r["copies"])}
             for r in run_query(sql_duplicate_id_samples())]
            if dups["duplicate_id_values"] else []
        )
    profile["duplicates"] = dups

    # 4a. Y/N flags --------------------------------------------------------------------
    with _Timer("Y/N indicator columns", timings):
        flag_row = run_query(sql_flags())[0]
        flags = []
        for col in FLAG_COLUMNS:
            entry = {k: int(flag_row[f"{col}|{k}"]) for k in ("Y", "N", "missing", "other")}
            entry["column"] = col
            entry["missing_pct"] = _pct(entry["missing"], total)
            entry["other_values"] = (
                _samples(run_query(sql_flag_other_values(col)))
                if entry["other"] else []
            )
            flags.append(entry)
    profile["flags"] = flags

    # 4b. Categorical value distributions -------------------------------------------------
    with _Timer("categorical value distributions", timings):
        categorical = []
        for col in CATEGORICAL_COLUMNS:
            top = [{"value": r["value"], "n": int(r["n"]), "pct": _pct(int(r["n"]), total)}
                   for r in run_query(sql_top_values(col))]
            categorical.append({"column": col, "distinct": int(distinct[col]), "top_values": top})
    profile["categorical"] = categorical

    # 5 + 6 + 7. Types, number formats, date formats ----------------------------------------
    with _Timer("data types, numeric and date formats", timings):
        type_row = run_query(sql_types())[0]
        ranges = {k: _num(v) for k, v in run_query(sql_date_ranges())[0].items()}
        types = []
        for col in (*INTEGER_COLUMNS, *DECIMAL_COLUMNS, "location"):
            bad = int(type_row[f"{col}|bad"])
            non_null = total - next(c["null"] for c in columns if c["column"] == col)
            types.append({
                "column": col,
                "expected_type": expected_type(col),
                "non_null": non_null,
                "not_matching": bad,
                "samples": _samples(run_query(sql_type_samples(col))) if bad else [],
            })
        dates = []
        for col in TIMESTAMP_COLUMNS:
            entry = {k: int(type_row[f"{col}|{k}"]) for k in ("fmt_mdy", "fmt_iso", "fmt_other", "impossible")}
            entry.update({"column": col, "min": ranges.get(f"{col}|min"), "max": ranges.get(f"{col}|max")})
            invalid = entry["fmt_other"] + entry["impossible"]
            entry["invalid"] = invalid
            entry["samples"] = _samples(run_query(sql_type_samples(col))) if invalid else []
            dates.append(entry)
        numeric_ranges = {
            col: {"min": ranges.get(f"{col}|min"), "max": ranges.get(f"{col}|max")}
            for col in ("posted_speed_limit", "lane_cnt", "num_units", "injuries_total", "latitude", "longitude")
        }
    profile["types"] = types
    profile["dates"] = dates
    profile["numeric_ranges"] = numeric_ranges

    # 8. Out-of-range, date, consistency and domain rules ------------------------------------
    with _Timer("out-of-range, consistency and label rules", timings):
        rule_row = run_query(sql_rules())[0]
        results = []
        for rule in RULES:
            failed = int(rule_row[rule.rule_id])
            results.append({**asdict(rule), "failed": failed, "failed_pct": _pct(failed, total), "samples": []})
        failing = sorted((r for r in results if r["failed"]), key=lambda r: -r["failed"])[:max_rule_samples]
        by_id = {r.rule_id: r for r in RULES}
        for res in failing:
            res["samples"] = _samples(run_query(sql_rule_samples(by_id[res["rule_id"]])))
    for res in results:  # the SQL text is not needed in the report
        res.pop("predicate", None)
        res.pop("sample", None)
    profile["rules"] = results

    profile["timings_seconds"] = timings
    profile["duration_seconds"] = round(time.monotonic() - t_start, 1)
    log.info("Profiling finished in %.1fs", profile["duration_seconds"])
    return profile


# --------------------------------------------------------------------------
# Key findings (used by the report and the notes summary)
# --------------------------------------------------------------------------
def key_findings(profile: dict[str, Any]) -> list[str]:
    if profile.get("empty"):
        return ["The table is empty - load data before profiling."]
    total = int(profile["overview"]["total_rows"])
    out: list[str] = []
    d = profile["duplicates"]
    out.append(
        f"Duplicates: {d['duplicate_id_extra_rows']:,} extra rows share a CRASH_RECORD_ID "
        f"({d['duplicate_id_values']:,} ids); {d['full_row_extra_rows']:,} rows are exact copies of another row."
    )
    heavy = sorted((c for c in profile["columns"] if c["missing_pct"] >= 50), key=lambda c: -c["missing_pct"])
    if heavy:
        out.append(f"{len(heavy)} of 49 columns are at least 50% empty: "
                   + ", ".join(f"{c['column']} {c['missing_pct']}%" for c in heavy) + ".")
    disguised = sorted((c for c in profile["columns"] if c["unknown_like_pct"] >= 5),
                       key=lambda c: -c["unknown_like_pct"])
    if disguised:
        out.append("Disguised missing values (UNKNOWN / OTHER / UNABLE TO DETERMINE / NOT APPLICABLE): "
                   + ", ".join(f"{c['column']} {c['unknown_like_pct']}%" for c in disguised) + ".")
    bad_types = [t for t in profile["types"] if t["not_matching"]]
    out.append("Non-numeric or badly formatted values in typed columns: "
               + (", ".join(f"{t['column']} {t['not_matching']:,}" for t in bad_types) if bad_types else "none") + ".")
    bad_dates = [x for x in profile["dates"] if x["invalid"]]
    out.append("Invalid dates: " + (", ".join(f"{x['column']} {x['invalid']:,}" for x in bad_dates)
                                    if bad_dates else "none") + ".")
    flag_other = [f for f in profile["flags"] if f["other"]]
    if flag_other:
        out.append("Y/N columns with other values: "
                   + ", ".join(f"{f['column']} {f['other']:,}" for f in flag_other) + ".")
    for res in sorted((r for r in profile["rules"] if r["failed"] and r["severity"] != "INFO"),
                      key=lambda r: -r["failed"]):
        out.append(f"{res['rule_id']} {res['description']} ({res['column']}): {res['failed']:,} row(s) "
                   f"({_pct_text(res['failed'], total)}%) [{res['severity']}].")
    return out


# --------------------------------------------------------------------------
# Markdown report
# --------------------------------------------------------------------------
def _md_cell(value: Any) -> str:
    text = "" if value is None else str(value)
    text = text.replace("|", "\\|").replace("\n", " ")
    return text if len(text) <= 60 else text[:57] + "..."


def _samples_text(samples: list[dict[str, Any]]) -> str:
    return "; ".join(f"`{_md_cell(s.get('value'))}` x{int(s.get('n') or s.get('copies') or 0):,}" for s in samples)


def render_markdown(profile: dict[str, Any]) -> str:
    ov = profile["overview"]
    lines = [
        "# Raw Data Profiling Report - `staging.crashes_raw`",
        "",
        "> Generated automatically by `scripts/profiling.py` from the rows that are **actually loaded** in "
        "PostgreSQL. Read-only: the raw table was not modified.",
        "",
        f"- **Generated:** {profile['generated_at']}",
        f"- **Rows profiled:** {int(ov['total_rows'] or 0):,}",
        f"- **Source file(s):** {ov.get('last_source_file')} ({ov.get('source_files')} file(s))",
        f"- **Loaded at (`_loaded_at`):** {ov.get('last_loaded_at')}",
    ]
    if profile.get("empty"):
        lines += ["", "**The table is empty. Run the load step first.**", ""]
        return "\n".join(lines)
    total = int(ov["total_rows"])
    lines += [f"- **Profiling time:** {profile.get('duration_seconds')} s", "", "## Key findings", ""]
    lines += [f"{i}. {f}" for i, f in enumerate(key_findings(profile), 1)]

    lines += ["", "## 1. Missing values per column", "",
              "`null` = empty field in the CSV (stored as NULL). `blank` = only spaces. "
              "`unknown-like` = UNKNOWN / OTHER / UNABLE TO DETERMINE / NOT APPLICABLE (categorical columns only).",
              "", "| # | Column | Expected type | Missing | Missing % | Unknown-like % | Distinct | Max length |",
              "|---:|---|---|---:|---:|---:|---:|---:|"]
    for i, c in enumerate(profile["columns"], 1):
        ul = f"{c['unknown_like_pct']}" if c["column"] in CATEGORICAL_COLUMNS else ""
        lines.append(f"| {i} | `{c['column']}` | {c['expected_type']} | {c['missing']:,} | {c['missing_pct']} | "
                     f"{ul} | {c['distinct']:,} | {c['max_length'] if c['max_length'] is not None else ''} |")

    d = profile["duplicates"]
    lines += ["", "## 2-3. Duplicates", "", "| Check | Result |", "|---|---:|",
              f"| Exact duplicate records (all 49 columns equal) - extra rows | {d['full_row_extra_rows']:,} |",
              f"| Groups of exact duplicates | {d['full_row_duplicate_groups']:,} |",
              f"| CRASH_RECORD_ID values that appear more than once | {d['duplicate_id_values']:,} |",
              f"| Extra rows caused by repeated CRASH_RECORD_ID | {d['duplicate_id_extra_rows']:,} |",
              f"| Repeated ids whose rows have different values | {d['duplicate_ids_with_different_values']:,} |",
              f"| Rows with no CRASH_RECORD_ID | {d['null_crash_record_ids']:,} |"]
    if d.get("sample_duplicate_ids"):
        lines += ["", "Examples: " + _samples_text(d["sample_duplicate_ids"])]

    lines += ["", "## 4. Unexpected categorical values", "", "### Y/N indicator columns", "",
              "| Column | Y | N | Missing | Missing % | Other values |", "|---|---:|---:|---:|---:|---|"]
    for f in profile["flags"]:
        other = f"{f['other']:,}" + (f" ({_samples_text(f['other_values'])})" if f["other_values"] else "")
        lines.append(f"| `{f['column']}` | {f['Y']:,} | {f['N']:,} | {f['missing']:,} | {f['missing_pct']} | {other} |")

    lines += ["", "### Label checks", "", "| Rule | Column | Check | Failing rows | Examples |",
              "|---|---|---|---:|---|"]
    for r in (x for x in profile["rules"] if x["category"] == "domain"):
        lines.append(f"| {r['rule_id']} | `{r['column']}` | {r['description']} | {r['failed']:,} | "
                     f"{_samples_text(r['samples'])} |")

    lines += ["", "### Most frequent values (top 5)", "", "| Column | Distinct | Top values (share of all rows) |",
              "|---|---:|---|"]
    for c in profile["categorical"]:
        top = ", ".join(f"{'(empty)' if t['value'] is None else _md_cell(t['value'])} {t['pct']}%"
                        for t in c["top_values"][:5])
        lines.append(f"| `{c['column']}` | {c['distinct']:,} | {top} |")

    lines += ["", "## 5-7. Data types, numbers and dates", "",
              "Raw columns are TEXT on purpose. This table counts values that would **fail** a cast to the "
              "expected type in Phase 3.", "",
              "| Column | Expected type | Non-empty values | Not matching | Examples |", "|---|---|---:|---:|---|"]
    for t in profile["types"]:
        lines.append(f"| `{t['column']}` | {t['expected_type']} | {t['non_null']:,} | {t['not_matching']:,} | "
                     f"{_samples_text(t['samples'])} |")
    lines += ["", "| Date column | `MM/DD/YYYY HH:MI:SS AM` | ISO 8601 | Other format | Impossible date | "
              "Earliest valid | Latest valid |", "|---|---:|---:|---:|---:|---|---|"]
    for x in profile["dates"]:
        lines.append(f"| `{x['column']}` | {x['fmt_mdy']:,} | {x['fmt_iso']:,} | {x['fmt_other']:,} | "
                     f"{x['impossible']:,} | {x['min']} | {x['max']} |")
    lines += ["", "| Numeric column | Minimum | Maximum |", "|---|---:|---:|"]
    for col, mm in profile["numeric_ranges"].items():
        lines.append(f"| `{col}` | {mm['min']} | {mm['max']} |")

    lines += ["", "## 8. Out-of-range, date and consistency rules", "",
              "| Rule | Severity | Column | Check | Failing rows | % of rows | Examples |",
              "|---|---|---|---|---:|---:|---|"]
    for r in (x for x in profile["rules"] if x["category"] != "domain"):
        lines.append(f"| {r['rule_id']} | {r['severity']} | `{r['column']}` | {r['description']} | "
                     f"{r['failed']:,} | {_pct_text(r['failed'], total)} | {_samples_text(r['samples'])} |")

    lines += ["", "## Method", "",
              "- All numbers come from SQL queries on `staging.crashes_raw` (see `scripts/profiling.py`).",
              "- Values are cast only inside the queries (`CASE WHEN value ~ pattern THEN value::numeric END`), "
              "so a bad value is counted instead of stopping the query. PostgreSQL 16 `pg_input_is_valid()` "
              "detects impossible dates such as 02/30/2020.",
              "- Severity: ERROR = must be fixed or excluded in Phase 3; WARN = suspicious, decide a rule in "
              "Phase 3; INFO = fact to know.",
              f"- Query time per step (s): {profile.get('timings_seconds')}", ""]
    return "\n".join(lines)


NOTES_START = "<!-- PROFILE-SUMMARY:START -->"
NOTES_END = "<!-- PROFILE-SUMMARY:END -->"


def render_notes_summary(profile: dict[str, Any]) -> str:
    """Short block for docs/phase2_notes.md (replaced after every profiling run)."""
    ov = profile["overview"]
    if profile.get("empty"):
        return "_Profiling ran on an empty table. Load the data and run the profiler again._"
    total = int(ov["total_rows"])
    complete = sum(1 for c in profile["columns"] if c["missing"] == 0)
    lines = [
        f"_Verified on the loaded data: {total:,} rows from `{ov.get('last_source_file')}` "
        f"(loaded {ov.get('last_loaded_at')}). Generated {profile['generated_at']} by `scripts/profiling.py`. "
        "Full report: [`profiling_report.md`](profiling_report.md)._",
        "",
        f"- Columns with no missing value: **{complete} of 49**.",
    ]
    lines += [f"- {f}" for f in key_findings(profile)]
    return "\n".join(lines)


def write_outputs(profile: dict[str, Any], out_dir: Path, notes_file: Path | None) -> list[Path]:
    """Write the Markdown + JSON report and refresh the summary block in the notes."""
    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "profiling_report.md"
    json_path = out_dir / "profiling_report.json"
    md_path.write_text(render_markdown(profile), encoding="utf-8")
    json_path.write_text(json.dumps(profile, indent=2, default=str), encoding="utf-8")
    written = [md_path, json_path]
    if notes_file is not None and notes_file.is_file():
        text = notes_file.read_text(encoding="utf-8")
        pattern = re.compile(re.escape(NOTES_START) + r".*?" + re.escape(NOTES_END), re.DOTALL)
        if pattern.search(text):
            block = f"{NOTES_START}\n{render_notes_summary(profile)}\n{NOTES_END}"
            notes_file.write_text(pattern.sub(lambda _m: block, text), encoding="utf-8")
            written.append(notes_file)
        else:
            log.warning("Summary markers not found in %s - notes not updated", notes_file.name)
    return written
