"""SCENARIO B - intentional bad data: prove that the quality rules catch errors and halt.

    docker compose run --rm transform bad-data-test        (run Scenario A = transform first)

The real data is NEVER touched. Everything happens on isolated copies:

  B1  Gate 1 (Python pre-load validation) on a COPY of 200 rows of the latest clean file,
      with planted errors: duplicate crash_record_id, negative injuries_total,
      damage label that has no dimension row (invalid foreign key), missing crash_date.
      Expected: PreLoadValidationError.

  B2  Gate 2 (sql/quality_checks.sql) on the isolated schema qa_test:
        - 1,000 real rows copied from core into tables WITHOUT constraints
          (like a table loaded by a buggy tool or with FK triggers disabled),
        - baseline run of the checks: must PASS (control experiment),
        - then planted: duplicate primary key, negative injury count, orphan foreign key,
        - checks run again: must FAIL on PK01, NR01, FK01, RC02.

  B3  The same three errors inserted into a copy WITH the core constraints:
      PostgreSQL itself rejects every one (third line of defense).

Finally qa_test is dropped (the database returns to its valid state), production row
counts are compared before/after, and the run HALTS with QualityCheckError -> exit code 3,
exactly like the real pipeline does when bad data is detected.
"""

from __future__ import annotations

import csv
import logging
from typing import Any

from . import database as db
from .config import Settings
from .logger import banner
from .quality_checks import QualityCheckError, QualityReport, log_summary, run_checks, save_results, write_report
from .validation import REJECTED_COLUMNS, PreLoadValidationError, ValidationReport, validate_clean_file

log = logging.getLogger("bad_data")

QA_SCHEMA = "qa_test"
SAMPLE_ROWS = 1000
EXPECTED_SQL_FAILURES = {"PK01", "NR01", "FK01", "RC02"}
EXPECTED_VALIDATION_FAILURES = {"P04", "P06", "P07"}
DIMENSIONS = ("weather_condition", "lighting_condition", "roadway_surface_condition",
              "first_crash_type", "contributory_cause", "damage_category")


def _fingerprint(conn: Any) -> tuple:
    return tuple(db.query(conn, """
        SELECT (SELECT count(*) FROM core.crashes) AS core_rows,
               (SELECT max(_loaded_at) FROM core.crashes) AS core_loaded_at,
               (SELECT count(*) FROM staging.crashes_raw) AS raw_rows,
               (SELECT max(_loaded_at) FROM staging.crashes_raw) AS raw_loaded_at""")[0].values())


# ---------------------------------------------------------------------------
# B1 - pre-load validation on a corrupted copy of the clean file
# ---------------------------------------------------------------------------
def scenario_b1(settings: Settings, run_id: str) -> ValidationReport:
    banner(log, "B1: PYTHON PRE-LOAD VALIDATION on a corrupted copy of the clean file")
    files = sorted(settings.clean_data_dir.glob("crashes_clean_2*.csv"), key=lambda p: p.stat().st_mtime)
    if not files:
        raise RuntimeError("No clean file in data/clean - run Scenario A first: docker compose run --rm transform")
    source = files[-1]
    with open(source, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader)
        rows = [row for _, row in zip(range(200), reader, strict=False)]
    if len(rows) < 50:
        raise RuntimeError(f"{source.name} has only {len(rows)} rows; Scenario B1 needs at least 50")
    col = {name: i for i, name in enumerate(header)}

    rows.insert(11, list(rows[10]))                      # 1. duplicate primary key (next to its copy)
    rows[20][col["injuries_total"]] = "-3"               # 2. negative value where prohibited
    rows[30][col["damage"]] = "UNKNOWN DAMAGE"           # 3. label without a dimension row = invalid FK
    rows[40][col["crash_date"]] = ""                     # 4. required field missing
    log.info("Planted in a copy of %s: duplicate id (line 13), injuries_total=-3 (line 22), "
             "damage='UNKNOWN DAMAGE' (line 32), empty crash_date (line 42)", source.name)

    bad_clean = settings.clean_data_dir / f"bad_data_test_clean_{run_id}.csv"
    bad_rejected = settings.clean_data_dir / f"bad_data_test_rejected_{run_id}.csv"
    with open(bad_clean, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh, lineterminator="\n")
        writer.writerow(header)
        writer.writerows(rows)
    with open(bad_rejected, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh, lineterminator="\n").writerow(REJECTED_COLUMNS)
    try:
        validate_clean_file(bad_clean, bad_rejected, raw_rows=len(rows), expected_clean=len(rows),
                            expected_rejected=0, max_reject_ratio=settings.max_reject_ratio)
    except PreLoadValidationError as exc:
        failed = {c.check_id for c in exc.report.checks if c.status == "FAIL"}
        log.error("B1 RESULT: gate 1 FAILED as expected (%s) -> the load would be stopped before any insert",
                  ", ".join(sorted(failed)))
        if not EXPECTED_VALIDATION_FAILURES <= failed:
            raise RuntimeError(
                f"B1: expected failures {sorted(EXPECTED_VALIDATION_FAILURES)}, got {sorted(failed)}") from exc
        return exc.report
    finally:
        bad_clean.unlink(missing_ok=True)
        bad_rejected.unlink(missing_ok=True)
    raise RuntimeError("B1: pre-load validation did NOT detect the planted errors")


# ---------------------------------------------------------------------------
# B2 - post-load SQL checks on the isolated schema qa_test
# ---------------------------------------------------------------------------
def _build_qa_schema(conn: Any) -> None:
    conn.execute(f"DROP SCHEMA IF EXISTS {QA_SCHEMA} CASCADE")
    conn.execute(f"CREATE SCHEMA {QA_SCHEMA}")
    # LIKE without INCLUDING = same columns, but no primary key, foreign key or CHECK constraint.
    conn.execute(f"CREATE TABLE {QA_SCHEMA}.crashes (LIKE core.crashes)")
    for dim in DIMENSIONS:
        conn.execute(f"CREATE TABLE {QA_SCHEMA}.{dim} (LIKE core.{dim})")
        conn.execute(f"INSERT INTO {QA_SCHEMA}.{dim} SELECT * FROM core.{dim}")
    for table in ("crashes_raw", "cleaning_runs", "crashes_rejected"):
        conn.execute(f"CREATE TABLE {QA_SCHEMA}.{table} (LIKE staging.{table})")
    conn.execute(f"INSERT INTO {QA_SCHEMA}.crashes "
                 f"SELECT * FROM core.crashes ORDER BY crash_record_id LIMIT {SAMPLE_ROWS}")
    conn.execute(f"""
        INSERT INTO {QA_SCHEMA}.crashes_raw
        SELECT DISTINCT ON (btrim(r.crash_record_id)) r.*
        FROM staging.crashes_raw r
        WHERE btrim(r.crash_record_id) IN (SELECT crash_record_id FROM {QA_SCHEMA}.crashes)
        ORDER BY btrim(r.crash_record_id)""")
    conn.execute(f"""
        INSERT INTO {QA_SCHEMA}.cleaning_runs
            (run_id, status, started_at, raw_source_file, raw_loaded_at, raw_rows, clean_rows, rejected_rows,
             duplicate_rows_removed)
        SELECT 'qa-baseline', 'SUCCESS', now(), max(_source_file), max(_loaded_at), count(*), count(*), 0, 0
        FROM {QA_SCHEMA}.crashes_raw""")


def _checks_on_qa(conn: Any, run_id: str) -> QualityReport:
    with conn.transaction():
        return run_checks(lambda sql: db.query(conn, sql), search_path=QA_SCHEMA, context="bad-data-test")


def scenario_b2(conn: Any, run_id: str) -> tuple[QualityReport, QualityReport]:
    banner(log, f"B2: POST-LOAD SQL CHECKS on the isolated schema {QA_SCHEMA} (no constraints)")
    _build_qa_schema(conn)
    n = db.scalar(conn, f"SELECT count(*) FROM {QA_SCHEMA}.crashes")
    log.info("%s.crashes: %s real rows copied from core (tables without PK/FK/CHECK)", QA_SCHEMA, n)

    log.info("Baseline (before planting errors) - every mandatory check must PASS:")
    baseline = _checks_on_qa(conn, run_id)
    log_summary(baseline, log)
    if not baseline.passed:
        raise RuntimeError("B2 baseline failed - the sample itself is not clean, the test would prove nothing")

    first = f"(SELECT crash_record_id FROM {QA_SCHEMA}.crashes ORDER BY crash_record_id OFFSET %s LIMIT 1)"
    conn.execute(f"INSERT INTO {QA_SCHEMA}.crashes SELECT * FROM {QA_SCHEMA}.crashes ORDER BY crash_record_id LIMIT 1")
    conn.execute(f"UPDATE {QA_SCHEMA}.crashes SET injuries_total = -5 WHERE crash_record_id = {first % 10}")
    conn.execute(f"UPDATE {QA_SCHEMA}.crashes SET weather_condition_id = 9999 WHERE crash_record_id = {first % 20}")
    log.info("Planted: 1 duplicate primary key, injuries_total = -5 on 1 row, weather_condition_id = 9999 "
             "(no such dimension row) on 1 row")

    log.info("Checks after planting the errors:")
    after = _checks_on_qa(conn, run_id)
    log_summary(after, log)
    failed = {r.check_id for r in after.failed}
    if not EXPECTED_SQL_FAILURES <= failed:
        raise RuntimeError(f"B2: expected failures {sorted(EXPECTED_SQL_FAILURES)}, got {sorted(failed)}")
    log.error("B2 RESULT: %d mandatory check(s) FAILED as expected: %s", len(failed), ", ".join(sorted(failed)))
    return baseline, after


# ---------------------------------------------------------------------------
# B3 - the same errors against the real constraint definitions
# ---------------------------------------------------------------------------
def scenario_b3(conn: Any) -> list[tuple[str, str]]:
    banner(log, "B3: DATABASE CONSTRAINTS (copy of core.crashes WITH its PK and CHECK constraints)")
    columns = [r["column_name"] for r in db.query(conn, """
        SELECT column_name FROM information_schema.columns
        WHERE table_schema = 'core' AND table_name = 'crashes' AND is_generated = 'NEVER'
        ORDER BY ordinal_position""")]

    def select_list(overrides: dict[str, str]) -> str:
        return ", ".join(overrides.get(c, c) for c in columns)

    target = f"{QA_SCHEMA}.crashes_constrained ({', '.join(columns)})"
    conn.execute(f"CREATE TABLE {QA_SCHEMA}.crashes_constrained (LIKE core.crashes INCLUDING ALL)")
    conn.execute(f"ALTER TABLE {QA_SCHEMA}.weather_condition ADD PRIMARY KEY (weather_condition_id)")
    conn.execute(f"ALTER TABLE {QA_SCHEMA}.crashes_constrained ADD FOREIGN KEY (weather_condition_id) "
                 f"REFERENCES {QA_SCHEMA}.weather_condition (weather_condition_id)")
    good = (f"FROM {QA_SCHEMA}.crashes WHERE injuries_total >= 0 "
            f"AND weather_condition_id IN (SELECT weather_condition_id FROM {QA_SCHEMA}.weather_condition) "
            f"ORDER BY crash_record_id DESC LIMIT 1")
    conn.execute(f"INSERT INTO {target} SELECT {select_list({})} {good}")  # one valid row
    attempts = (
        ("duplicate primary key", f"INSERT INTO {target} SELECT {select_list({})} {good}"),
        ("negative injuries_total", f"INSERT INTO {target} SELECT "
         f"{select_list({'crash_record_id': quote_id('qa-negative'), 'injuries_total': '-5'})} {good}"),
        ("orphan foreign key", f"INSERT INTO {target} SELECT "
         f"{select_list({'crash_record_id': quote_id('qa-orphan'), 'weather_condition_id': '9999'})} {good}"),
    )
    results = []
    for label, sql in attempts:
        try:
            with conn.transaction():  # savepoint: the failed insert is undone, the test continues
                conn.execute(sql)
            results.append((label, "NOT rejected"))
            log.error("  %-25s -> accepted (constraint missing!)", label)
        except Exception as exc:  # noqa: BLE001 - we want the database's own error text
            message = " ".join(str(exc).split())[:160]
            results.append((label, message))
            log.info("  %-25s -> rejected by PostgreSQL: %s", label, message)
    if any(r == "NOT rejected" for _, r in results):
        raise RuntimeError("B3: a constraint did not reject bad data")
    return results


def quote_id(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


# ---------------------------------------------------------------------------
# Driver
# ---------------------------------------------------------------------------
def run_bad_data_test(conn: Any, settings: Settings, run_id: str, metrics: dict) -> None:
    banner(log, "SCENARIO B - INTENTIONAL BAD DATA (isolated copies; production data is never touched)")
    before = _fingerprint(conn)
    try:
        b1 = scenario_b1(settings, run_id)
        baseline, b2 = scenario_b2(conn, run_id)
        b3 = scenario_b3(conn)
    finally:
        conn.execute(f"DROP SCHEMA IF EXISTS {QA_SCHEMA} CASCADE")
        log.info("Cleanup: schema %s dropped - database back to its valid state", QA_SCHEMA)
    after = _fingerprint(conn)
    unchanged = before == after
    log.info("Production check: core.crashes and staging.crashes_raw %s (core rows, raw rows before %s, "
             "after %s; load times compared too)", "UNCHANGED" if unchanged else "CHANGED!", before[:3:2], after[:3:2])
    if not unchanged:
        raise RuntimeError("Production data changed during the bad-data test")

    save_results(conn, run_id, b2)
    path = settings.profile_output_dir / "bad_data_test_report.md"
    write_report(b2, path, run_id, "Bad-Data Test Report - Scenario B (expected result: FAIL and HALT)")
    lines = path.read_text(encoding="utf-8").splitlines()
    extra = [
        "", "## Planted errors", "",
        "| Layer | Planted error | Caught by |", "|---|---|---|",
        "| B1 clean file | duplicate crash_record_id | P07 |",
        "| B1 clean file | injuries_total = -3 | P06 |",
        "| B1 clean file | damage = 'UNKNOWN DAMAGE' (no dimension row = invalid FK) | P06 |",
        "| B1 clean file | crash_date empty | P04 |",
        "| B2 qa_test | duplicate primary key | PK01 (+ RC02 row count) |",
        "| B2 qa_test | injuries_total = -5 | NR01 |",
        "| B2 qa_test | weather_condition_id = 9999 (orphan) | FK01 |",
        "", "## B1 - Python pre-load validation (gate 1)", "",
        "| Check | Status | Problems | Example |", "|---|---|---:|---|",
        *[f"| {c.check_id} {c.description} | {c.status} | {c.failures} | {(c.examples or [''])[0]} |"
          for c in b1.checks],
        "", "## B2 baseline before planting (control: must PASS)", "",
        f"- {sum(r.status == 'PASS' for r in baseline.results)} PASS, {len(baseline.failed)} mandatory FAIL",
        "", "## B3 - PostgreSQL constraints on a copy with the core constraints", "",
        "| Attempt | Database answer |", "|---|---|",
        *[f"| {label} | {msg} |" for label, msg in b3],
        "", "## Safety", "",
        f"- Schema `{QA_SCHEMA}` dropped after the test; production row counts and load times identical before/after.",
        "",
    ]
    path.write_text("\n".join(lines + extra), encoding="utf-8")
    log.info("Bad-data test report written: %s", path)
    metrics["quality"] = f"FAIL as expected ({', '.join(r.check_id for r in b2.failed)})"
    metrics["pre_load_validation"] = "FAIL as expected (" + ", ".join(
        c.check_id for c in b1.checks if c.status == "FAIL") + ")"
    log.error("SCENARIO B RESULT: the quality rules detected every planted error. The pipeline halts now (exit 3).")
    raise QualityCheckError(b2)
