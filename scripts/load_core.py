"""LOAD (Phase 3): validated clean file -> star schema, with the quality gate before COMMIT.

Everything below happens in ONE PostgreSQL transaction:

    BEGIN
      create_temp_table   (sql/transformations.sql)
      COPY clean CSV  -> tmp_clean_crashes          (PostgreSQL casts every value to its type)
      load_dimensions     (new labels -> dimension rows, stable surrogate ids)
      load_fact           (TRUNCATE core.crashes + INSERT ... SELECT with LEFT JOINs)
      COPY rejected CSV -> staging.crashes_rejected (traceability: every raw row is accounted for)
      label-mapping check (every label found its dimension row)
      POST-LOAD QUALITY CHECKS (sql/quality_checks.sql)
         any MANDATORY FAIL -> QualityCheckError -> ROLLBACK (core keeps its previous good data)
    COMMIT

So bad data can never become visible to the analytical views.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import database as db
from .cleaning import CLEAN_COLUMNS
from .config import PROJECT_ROOT
from .logger import fmt_duration, fmt_int
from .quality_checks import CheckResult, QualityReport, enforce, log_summary, run_checks
from .validation import REJECTED_COLUMNS

if TYPE_CHECKING:
    import psycopg

log = logging.getLogger("load_core")

TRANSFORMATIONS_SQL = PROJECT_ROOT / "sql" / "transformations.sql"
CHUNK = 1024 * 1024
LABEL_DIMENSIONS = (  # clean column -> (dimension table, label column)
    ("weather_condition", "core.weather_condition", "weather_condition_name"),
    ("lighting_condition", "core.lighting_condition", "lighting_condition_name"),
    ("roadway_surface_cond", "core.roadway_surface_condition", "roadway_surface_condition_name"),
    ("first_crash_type", "core.first_crash_type", "first_crash_type_name"),
    ("prim_contributory_cause", "core.contributory_cause", "contributory_cause_name"),
    ("sec_contributory_cause", "core.contributory_cause", "contributory_cause_name"),
    ("damage", "core.damage_category", "damage_category_name"),
)


class LoadError(Exception):
    """The load into the relational model failed; the transaction was rolled back."""


@dataclass
class LoadResult:
    rows_loaded: int
    rows_rejected: int
    rows_replaced: int
    dimension_rows: dict[str, int]
    quality: QualityReport
    duration_seconds: float


def read_sql_steps(path: Path = TRANSFORMATIONS_SQL) -> dict[str, str]:
    """Split transformations.sql into its named steps ('-- @step <name>' lines)."""
    steps: dict[str, str] = {}
    current: str | None = None
    for line in path.read_text(encoding="utf-8").splitlines():
        match = re.match(r"--\s*@step\s+(\w+)", line)
        if match:
            current = match.group(1)
            steps[current] = ""
        elif current is not None:
            steps[current] += line + "\n"
    expected = {"create_temp_table", "load_dimensions", "load_fact"}
    if set(steps) != expected:
        raise LoadError(f"{path.name} must contain the steps {sorted(expected)}, found {sorted(steps)}")
    return steps


def _copy_file(cur: Any, sql: str, path: Path) -> None:
    """Stream a CSV file into COPY ... FROM STDIN, 1 MB at a time (constant memory)."""
    with cur.copy(sql) as copy, open(path, "rb") as fh:
        while chunk := fh.read(CHUNK):
            copy.write(chunk)


def label_mapping_check(conn: "psycopg.Connection") -> CheckResult:
    """FK09: every label in the clean data found its dimension row (no silent NULL foreign keys)."""
    parts = [
        f"(SELECT count(*) FROM tmp_clean_crashes t LEFT JOIN {table} d ON d.{label} = t.{col} "
        f"WHERE t.{col} IS NOT NULL AND d.{label} IS NULL)"
        for col, table, label in LABEL_DIMENSIONS
    ]
    unmapped = int(db.scalar(conn, "SELECT " + " + ".join(parts)))
    return CheckResult("FK09", "B. Foreign key", "every category label found its dimension row (load-time)",
                       "MANDATORY", float(unmapped), 0.0, "unmapped labels", "PASS" if unmapped == 0 else "FAIL")


def load_clean_data(conn: "psycopg.Connection", *, clean_path: Path, rejected_path: Path, run_id: str,
                    expected_rows: int, before_commit: Any = None) -> LoadResult:
    """Load the validated files and run the quality gate. Raises QualityCheckError / LoadError on failure.

    before_commit(conn, report): optional callback (used to mark the run SUCCESS in the same transaction).
    """
    steps = read_sql_steps()
    t0 = time.monotonic()
    with conn.transaction():  # COMMIT at the end, ROLLBACK on any exception
        with conn.cursor() as cur:
            cur.execute("SET LOCAL lock_timeout = '30s'")
            previous = int(db.scalar(conn, "SELECT count(*) FROM core.crashes"))

            log.info("Step create_temp_table + COPY %s", clean_path.name)
            cur.execute(steps["create_temp_table"])
            columns = ", ".join(CLEAN_COLUMNS)
            # HEADER MATCH: PostgreSQL itself checks that the file header equals the column list.
            _copy_file(cur, f"COPY tmp_clean_crashes ({columns}) FROM STDIN WITH (FORMAT csv, HEADER MATCH)",
                       clean_path)
            staged = int(db.scalar(conn, "SELECT count(*) FROM tmp_clean_crashes"))
            if staged != expected_rows:
                raise LoadError(f"COPY staged {staged:,} rows, the validated file has {expected_rows:,}")
            log.info("  %s clean rows copied into tmp_clean_crashes (typed)", fmt_int(staged))

            log.info("Step load_dimensions (new labels -> dimension rows)")
            cur.execute(steps["load_dimensions"])

            log.info("Step load_fact (TRUNCATE + INSERT core.crashes with LEFT JOINs to the dimensions)")
            cur.execute(steps["load_fact"])
            loaded = int(db.scalar(conn, "SELECT count(*) FROM core.crashes"))
            log.info("  core.crashes: %s rows loaded (%s replaced)", fmt_int(loaded), fmt_int(previous))

            log.info("COPY %s -> staging.crashes_rejected", rejected_path.name)
            _copy_file(cur, f"COPY staging.crashes_rejected ({', '.join(REJECTED_COLUMNS)}) "
                            "FROM STDIN WITH (FORMAT csv, HEADER MATCH)", rejected_path)
            rejected = int(db.scalar(conn, "SELECT count(*) FROM staging.crashes_rejected WHERE run_id = %s",
                                     (run_id,)))

            dims = {t: int(db.scalar(conn, f"SELECT count(*) FROM {t}"))
                    for t in sorted({t for _, t, _ in LABEL_DIMENSIONS})}

            # ---- quality gate: inside the transaction, before COMMIT --------------------
            mapping = label_mapping_check(conn)
            report = run_checks(lambda sql: db.query(conn, sql), context="transform-gate", extra=[mapping])
            log_summary(report)
            enforce(report)  # raises QualityCheckError -> ROLLBACK
            if before_commit is not None:
                before_commit(conn, report)
    duration = round(time.monotonic() - t0, 1)
    log.info("COMMIT: core.crashes now holds %s clean rows (load + quality gate took %s)",
             fmt_int(loaded), fmt_duration(duration))
    return LoadResult(rows_loaded=loaded, rows_rejected=rejected, rows_replaced=previous,
                      dimension_rows=dims, quality=report, duration_seconds=duration)
