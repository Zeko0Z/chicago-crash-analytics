"""Unit tests for the profiler without a database.

A fake query function answers every profiling query with simple numbers.
The real queries were also run against PostgreSQL 16 (see docs/phase2_testing_report.md).
"""

import json
import re

from scripts.columns import STAGING_SOURCE_COLUMNS
from scripts.profiling import (
    NOTES_END,
    NOTES_START,
    RULES,
    run_profile,
    sql_column_stats,
    sql_duplicates,
    sql_rules,
    write_outputs,
)

ALIAS = re.compile(r'AS "([^"]+)"')


def fake_query(sql: str):
    """Pretend database: 1,000 rows, lane_cnt mostly empty, rule R07 fails twice."""
    if sql.startswith("SET "):
        return []
    if "count(DISTINCT _source_file)" in sql:
        return [{"total_rows": 1000, "source_files": 1, "first_source_file": "crashes_x.csv",
                 "last_source_file": "crashes_x.csv", "first_loaded_at": "2026-11-21 10:00:00+00",
                 "last_loaded_at": "2026-11-21 10:00:00+00"}]
    aliases = ALIAS.findall(sql)
    if aliases and "GROUP BY" not in sql.split("FROM")[-1]:
        row = {a: 0 for a in aliases}
        for a in aliases:
            if a.endswith("|non_null"):
                row[a] = 100 if a.startswith("lane_cnt") else 1000
        if "R07" in row:
            row["R07"] = 2
        if "total_rows" in sql:
            row["total_rows"] = 1000
        return [row]
    if "full_dups" in sql:
        return [{"full_row_duplicate_groups": 0, "full_row_extra_rows": 0, "duplicate_id_values": 0,
                 "duplicate_id_extra_rows": 0, "duplicate_ids_with_different_values": 0,
                 "null_crash_record_ids": 0}]
    return [{"value": "1191625", "n": 2}]


def test_sql_covers_every_column_and_rule():
    stats = sql_column_stats()
    for col in STAGING_SOURCE_COLUMNS:
        assert f'"{col}|non_null"' in stats
    assert all(f'"{r.rule_id}"' in sql_rules() for r in RULES)
    assert len({r.rule_id for r in RULES}) == len(RULES)
    assert "md5(ROW(" in sql_duplicates()


def test_profile_report_and_notes(tmp_path):
    profile = run_profile(fake_query)
    assert profile["overview"]["total_rows"] == 1000
    lane = next(c for c in profile["columns"] if c["column"] == "lane_cnt")
    assert lane["missing"] == 900 and lane["missing_pct"] == 90.0
    r07 = next(r for r in profile["rules"] if r["rule_id"] == "R07")
    assert r07["failed"] == 2 and r07["samples"][0]["value"] == "1191625"  # sample kept as raw text

    notes = tmp_path / "phase2_notes.md"
    notes.write_text(f"# Notes\n{NOTES_START}\nold\n{NOTES_END}\nend\n", encoding="utf-8")
    written = write_outputs(profile, tmp_path, notes)
    assert len(written) == 3
    report = (tmp_path / "profiling_report.md").read_text(encoding="utf-8")
    assert "lane_cnt" in report and "More than 12 lanes" in report
    assert json.loads((tmp_path / "profiling_report.json").read_text())["overview"]["total_rows"] == 1000
    text = notes.read_text(encoding="utf-8")
    assert "old" not in text and "1,000 rows" in text and text.endswith("end\n")


def test_empty_table(tmp_path):
    def empty(sql):
        if sql.startswith("SET "):
            return []
        return [{"total_rows": 0, "source_files": 0, "first_source_file": None, "last_source_file": None,
                 "first_loaded_at": None, "last_loaded_at": None}]

    profile = run_profile(empty)
    assert profile["empty"] is True
    write_outputs(profile, tmp_path, None)
    assert "empty" in (tmp_path / "profiling_report.md").read_text(encoding="utf-8")
