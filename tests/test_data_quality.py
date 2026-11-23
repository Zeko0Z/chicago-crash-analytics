"""Unit tests for the post-load quality gate (scripts/quality_checks.py) and the SQL files.

The SQL itself was executed against PostgreSQL 16 (see docs/phase3_testing_report.md);
here we test the fail-fast logic with simulated query results, and the structure of the SQL.
"""

import re

import pytest

from scripts.load_core import read_sql_steps
from scripts.quality_checks import QUALITY_SQL, QualityCheckError, enforce, run_checks, write_report
from tests.conftest import ROOT


def _row(check_id, severity, measured, threshold, status):
    return {"check_id": check_id, "category": "X", "check_name": f"rule {check_id}", "severity": severity,
            "measured": measured, "threshold": threshold, "unit": "rows", "status": status}


def fake_db(rows):
    executed = []

    def run(sql):
        executed.append(sql)
        return rows if sql.lstrip().startswith("--") or sql.lstrip().upper().startswith("WITH") else []
    return run, executed


def test_all_pass_does_not_raise():
    run, executed = fake_db([_row("PK01", "MANDATORY", 0, 0, "PASS"), _row("IN01", "INFO", 10, None, "INFO")])
    report = run_checks(run)
    enforce(report)  # no exception
    assert report.passed
    assert executed[0] == "SET LOCAL search_path TO core, staging, public"
    assert executed[-1] == "SET LOCAL search_path TO DEFAULT"


def test_mandatory_failure_halts_but_warning_does_not():
    run, _ = fake_db([_row("PK01", "MANDATORY", 3, 0, "FAIL"), _row("NR10", "WARNING", 5, 0, "FAIL")])
    report = run_checks(run, search_path="qa_test", context="bad-data-test")
    assert [r.check_id for r in report.failed] == ["PK01"] and [r.check_id for r in report.warnings] == ["NR10"]
    with pytest.raises(QualityCheckError, match="PK01"):
        enforce(report)

    run, _ = fake_db([_row("NR10", "WARNING", 5, 0, "FAIL")])
    enforce(run_checks(run))  # a warning alone never halts


def test_report_file(tmp_path):
    run, _ = fake_db([_row("FK01", "MANDATORY", 1, 0, "FAIL")])
    path = write_report(run_checks(run), tmp_path / "q.md", "run-1", "Title")
    text = path.read_text(encoding="utf-8")
    assert "**FAIL**" in text and "pipeline halted" in text


def test_quality_sql_covers_the_required_categories():
    sql = QUALITY_SQL.read_text(encoding="utf-8")
    ids = re.findall(r"SELECT '([A-Z]{2}\d{2})'", sql)
    assert len(ids) == len(set(ids))
    for prefix in ("PK", "FK", "NL", "NR", "RC"):  # PK, FK, null thresholds, numeric ranges, raw vs clean
        assert any(i.startswith(prefix) for i in ids), prefix
    # tables are referenced without schema: the runner chooses core/staging or qa_test via search_path
    assert not re.search(r"\b(FROM|JOIN)\s+(core|staging)\.", sql)


def test_transformations_sql_has_its_steps_and_uses_left_joins():
    steps = read_sql_steps()
    assert list(steps) == ["create_temp_table", "load_dimensions", "load_fact"]
    assert steps["load_fact"].count("LEFT JOIN core.") == 7
    assert "staging.crashes_raw" not in "".join(steps.values())  # raw layer is never touched


def test_phase3_schema_never_changes_the_raw_table():
    ddl = (ROOT / "sql" / "phase3_schema.sql").read_text(encoding="utf-8")
    assert "crashes_raw" not in ddl


def test_failed_run_never_overwrites_the_last_good_cleaning_report(tmp_path):
    from scripts.cleaning import CleaningStats
    from scripts.transformation import CleanOutput, write_cleaning_report

    stats = CleaningStats()
    stats.raw_rows, stats.clean_rows = 3, 3
    out = CleanOutput(tmp_path / "c.csv", tmp_path / "r.csv", stats, "snapshot.csv", None)
    good = write_cleaning_report(out, "run-good", tmp_path)
    failed = write_cleaning_report(out, "run-bad", tmp_path, failed=True)
    assert [p.name for p in good] == ["cleaning_report.md", "cleaning_report.json"]
    assert [p.name for p in failed] == ["cleaning_report_failed.md", "cleaning_report_failed.json"]
    assert "run-good" in (tmp_path / "cleaning_report.md").read_text()
    assert "FAILED RUN" in (tmp_path / "cleaning_report_failed.md").read_text()
