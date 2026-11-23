"""Unit tests for the pre-load validation gate (scripts/validation.py). No database needed."""

import csv
import json
from datetime import datetime

import pytest

from scripts.cleaning import CLEAN_COLUMNS, Cleaner, CleaningStats, to_csv_value
from scripts.validation import REJECTED_COLUMNS, PreLoadValidationError, validate_clean_file
from tests.conftest import make_record


def _clean_rows(n):
    cleaner = Cleaner(CleaningStats(), datetime(2026, 11, 21))
    rows = [cleaner.clean(make_record(i)) for i in range(1, n + 1)]
    return sorted(([to_csv_value(r[c]) for c in CLEAN_COLUMNS] for r in rows), key=lambda r: r[0])


def _write(tmp_path, rows, rejected=(), header=CLEAN_COLUMNS):
    clean, rej = tmp_path / "clean.csv", tmp_path / "rejected.csv"
    with open(clean, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(header)
        w.writerows(rows)
    with open(rej, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(REJECTED_COLUMNS)
        w.writerows(rejected)
    return clean, rej


def _validate(clean, rej, raw, clean_n, rejected_n=0):
    return validate_clean_file(clean, rej, raw_rows=raw, expected_clean=clean_n, expected_rejected=rejected_n,
                               max_reject_ratio=0.01)


def test_valid_file_passes(tmp_path):
    rows = _clean_rows(50)
    clean, rej = _write(tmp_path, rows)
    report = _validate(clean, rej, 50, 50)
    assert report.passed and report.clean_rows == 50 and len(report.checks) == 10


def _failed_ids(exc):
    return {c.check_id for c in exc.value.report.checks if c.status == "FAIL"}


def test_bad_data_is_caught_before_loading(tmp_path):
    rows = _clean_rows(50)
    col = {c: i for i, c in enumerate(CLEAN_COLUMNS)}
    rows.insert(6, list(rows[5]))                     # duplicate primary key
    rows[10][col["injuries_total"]] = "-3"           # negative value
    rows[20][col["damage"]] = "UNKNOWN DAMAGE"       # invalid foreign key label
    rows[30][col["crash_date"]] = ""                 # required field missing
    rows[40][col["crash_hour"]] = "abc"              # not convertible
    clean, rej = _write(tmp_path, rows)
    with pytest.raises(PreLoadValidationError) as exc:
        _validate(clean, rej, 51, 51)
    assert _failed_ids(exc) == {"P04", "P05", "P06", "P07"}
    assert "duplicate crash_record_id" in str(exc.value)


def test_schema_change_is_detected(tmp_path):
    header = list(CLEAN_COLUMNS[:-1]) + ["new_column"]
    clean, rej = _write(tmp_path, [], header=header)
    with pytest.raises(PreLoadValidationError) as exc:
        _validate(clean, rej, 0, 0)
    assert _failed_ids(exc) == {"P02"} and "new_column" in str(exc.value)


def test_row_count_reconciliation_and_reject_threshold(tmp_path):
    rows = _clean_rows(10)
    rejected = [["run", i, f"id{i}", "C05_INVALID_CRASH_DATE", "bad date", json.dumps({"crash_date": ""})]
                for i in range(5)]
    clean, rej = _write(tmp_path, rows, rejected)
    with pytest.raises(PreLoadValidationError) as exc:
        _validate(clean, rej, raw=20, clean_n=10, rejected_n=5)   # 20 != 10 + 5
    assert "P08" in _failed_ids(exc)
    with pytest.raises(PreLoadValidationError) as exc:
        _validate(clean, rej, raw=15, clean_n=10, rejected_n=5)   # counts fine, 33% rejected > 1%
    assert _failed_ids(exc) == {"P09"}


def test_missing_file_and_unknown_reject_rule(tmp_path):
    with pytest.raises(PreLoadValidationError) as exc:
        _validate(tmp_path / "none.csv", tmp_path / "none2.csv", 0, 0)
    assert _failed_ids(exc) == {"P01"}
    rows = _clean_rows(200)
    clean, rej = _write(tmp_path, rows, [["run", 1, "x", "MADE_UP_RULE", "?", "{}"]])
    with pytest.raises(PreLoadValidationError) as exc:
        _validate(clean, rej, 201, 200, 1)
    assert _failed_ids(exc) == {"P10"}
