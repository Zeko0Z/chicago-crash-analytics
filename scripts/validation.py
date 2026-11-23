"""PRE-LOAD VALIDATION (Phase 3, gate 1): check the cleaned file BEFORE the database load.

Nothing is written to PostgreSQL unless every check below passes.

  P01 file exists and is not empty
  P02 header = the expected 48 columns, same names, same order (no schema change)
  P03 every record has exactly 48 fields (file not truncated / corrupt)
  P04 required fields present: crash_record_id, crash_date, crash_hour, crash_day_of_week, crash_month
  P05 every value can be converted to its PostgreSQL type (timestamp, boolean, SMALLINT,
      INTEGER, NUMERIC(9,6)) and fits the column length
  P06 values are inside their allowed domain (ranges, label sets) - catches cleaning bugs
  P07 crash_record_id is unique (the file is sorted by id, so a duplicate is next to its copy)
  P08 row counts reconcile: raw = clean + rejected, file counts = cleaning counts, clean > 0
  P09 rejected share <= MAX_REJECT_RATIO of the raw rows
  P10 rejected-rows file is valid: known rule id for every row, raw values stored as JSON

If anything fails: PreLoadValidationError (message lists every failed check with examples),
the pipeline stops, exit code 2, and the database is not touched.
"""

from __future__ import annotations

import csv
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .cleaning import CLEAN_COLUMNS, DAMAGE_LABELS, INJURY_COLUMNS, REJECT_RULES, STREET_DIRECTIONS

log = logging.getLogger("validate")

REJECTED_COLUMNS: tuple[str, ...] = ("run_id", "raw_row_number", "crash_record_id", "rule_id", "reason", "raw_record")
REQUIRED_COLUMNS: tuple[str, ...] = ("crash_record_id", "crash_date", "crash_hour", "crash_day_of_week", "crash_month")
MAX_EXAMPLES = 5

# Maximum text length = VARCHAR size of the column in core.crashes / the dimension tables.
TEXT_LENGTH: dict[str, int] = {
    "crash_record_id": 128, "weather_condition": 100, "lighting_condition": 100, "roadway_surface_cond": 100,
    "first_crash_type": 100, "prim_contributory_cause": 150, "sec_contributory_cause": 150, "damage": 50,
    "crash_type": 50, "report_type": 50, "traffic_control_device": 100, "device_condition": 100,
    "trafficway_type": 100, "alignment": 100, "road_defect": 100, "most_severe_injury": 50,
    "work_zone_type": 50, "street_direction": 2, "street_name": 100, "idot_control_no": 50,
}
TIMESTAMP_COLUMNS = ("crash_date", "date_police_notified")
BOOLEAN_COLUMNS = ("crash_date_est_i", "intersection_related_i", "not_right_of_way_i", "hit_and_run_i",
                   "photos_taken_i", "statements_taken_i", "dooring_i", "work_zone_i", "workers_present_i")
# (min, max) allowed for whole-number columns
INTEGER_RANGE: dict[str, tuple[int, int]] = {
    "crash_hour": (0, 23), "crash_day_of_week": (1, 7), "crash_month": (1, 12),
    "posted_speed_limit": (5, 70), "lane_cnt": (0, 12), "num_units": (1, 32767),
    **{c: (0, 32767) for c in INJURY_COLUMNS},
    "street_no": (0, 2_147_483_647), "beat_of_occurrence": (0, 32767),
}
DECIMAL_RANGE: dict[str, tuple[Decimal, Decimal]] = {
    "latitude": (Decimal("41.6"), Decimal("42.1")), "longitude": (Decimal("-88.0"), Decimal("-87.5")),
}


class PreLoadValidationError(Exception):
    """The cleaned file failed pre-load validation; nothing was loaded."""

    def __init__(self, report: "ValidationReport") -> None:
        self.report = report
        failed = [c for c in report.checks if c.status == "FAIL"]
        details = "; ".join(f"{c.check_id} {c.description}: {c.failures:,} problem(s), e.g. {c.examples[:2]}"
                            for c in failed)
        super().__init__(f"Pre-load validation failed ({len(failed)} check(s)): {details}")


@dataclass
class CheckOutcome:
    check_id: str
    description: str
    failures: int = 0
    examples: list[str] = field(default_factory=list)

    @property
    def status(self) -> str:
        return "PASS" if self.failures == 0 else "FAIL"

    def add(self, example: str) -> None:
        self.failures += 1
        if len(self.examples) < MAX_EXAMPLES:
            self.examples.append(example)


@dataclass
class ValidationReport:
    checks: list[CheckOutcome]
    clean_rows: int = 0
    rejected_rows: int = 0

    @property
    def passed(self) -> bool:
        return all(c.status == "PASS" for c in self.checks)

    def as_dict(self) -> dict:
        return {"passed": self.passed, "clean_rows": self.clean_rows, "rejected_rows": self.rejected_rows,
                "checks": [{"check_id": c.check_id, "description": c.description, "status": c.status,
                            "failures": c.failures, "examples": c.examples} for c in self.checks]}


# ---------------------------------------------------------------------------
# Value validators: return an error text, or None when the value is fine
# ---------------------------------------------------------------------------
def _check_timestamp(value: str) -> str | None:
    try:
        datetime.strptime(value, "%Y-%m-%d %H:%M:%S")
        return None
    except ValueError:
        return "not a timestamp YYYY-MM-DD HH:MM:SS"


def _check_bool(value: str) -> str | None:
    return None if value in ("true", "false") else "not true/false"


def _make_int_check(col: str) -> Callable[[str], tuple[str | None, str | None]]:
    low, high = INTEGER_RANGE[col]

    def check(value: str) -> tuple[str | None, str | None]:
        try:
            number = int(value)
        except ValueError:
            return "not a whole number", None
        if col == "posted_speed_limit" and number % 5 != 0:
            return None, "not a multiple of 5"
        if not low <= number <= high:
            return None, f"outside {low}..{high}"
        return None, None
    return check


def _make_decimal_check(col: str) -> Callable[[str], tuple[str | None, str | None]]:
    low, high = DECIMAL_RANGE[col]

    def check(value: str) -> tuple[str | None, str | None]:
        try:
            number = Decimal(value)
        except InvalidOperation:
            return "not a decimal number", None
        if number.as_tuple().exponent < -6 or abs(number) >= 1000:
            return "does not fit NUMERIC(9,6)", None
        if not low <= number <= high:
            return None, f"outside {low}..{high}"
        return None, None
    return check


def validate_clean_file(clean_path: Path, rejected_path: Path, *, raw_rows: int, expected_clean: int,
                        expected_rejected: int, max_reject_ratio: float) -> ValidationReport:
    """Run P01-P10. Raises PreLoadValidationError when any check fails."""
    c = {cid: CheckOutcome(cid, desc) for cid, desc in (
        ("P01", "clean file exists and is not empty"),
        ("P02", "header has the expected 48 columns in order"),
        ("P03", "every record has 48 fields"),
        ("P04", "required fields are present"),
        ("P05", "values convert to their PostgreSQL types"),
        ("P06", "values are inside their allowed domain"),
        ("P07", "crash_record_id is unique"),
        ("P08", "row counts reconcile (raw = clean + rejected)"),
        ("P09", f"rejected rows <= {max_reject_ratio:.1%} of raw rows"),
        ("P10", "rejected-rows file is valid"),
    )}
    report = ValidationReport(checks=list(c.values()))

    if not clean_path.is_file() or clean_path.stat().st_size == 0:
        c["P01"].add(f"{clean_path} missing or empty")
        _finish(report)
        return report

    idx = {name: i for i, name in enumerate(CLEAN_COLUMNS)}
    int_checks = {col: _make_int_check(col) for col in INTEGER_RANGE}
    dec_checks = {col: _make_decimal_check(col) for col in DECIMAL_RANGE}
    rows = 0
    previous_id: str | None = None

    with open(clean_path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header is None or tuple(header) != CLEAN_COLUMNS:
            missing = [x for x in CLEAN_COLUMNS if x not in (header or [])]
            extra = [x for x in (header or []) if x not in CLEAN_COLUMNS]
            c["P02"].add(f"missing={missing} unexpected={extra}" if (missing or extra) else "columns in wrong order")
            _finish(report)
            return report  # without the right columns no other check is meaningful
        width = len(CLEAN_COLUMNS)

        for row in reader:
            rows += 1
            line = reader.line_num
            if len(row) != width:
                c["P03"].add(f"line {line}: {len(row)} fields")
                continue
            crash_id = row[0]
            for col in REQUIRED_COLUMNS:
                if row[idx[col]] == "":
                    c["P04"].add(f"line {line} ({crash_id or 'no id'}): {col} is empty")

            for col, value in zip(CLEAN_COLUMNS, row, strict=True):
                if value == "":
                    continue
                if col in TEXT_LENGTH and len(value) > TEXT_LENGTH[col]:
                    c["P05"].add(f"line {line}: {col} longer than {TEXT_LENGTH[col]} characters")
                elif col in TIMESTAMP_COLUMNS:
                    err = _check_timestamp(value)
                    if err:
                        c["P05"].add(f"line {line}: {col}={value!r} {err}")
                elif col in BOOLEAN_COLUMNS:
                    err = _check_bool(value)
                    if err:
                        c["P05"].add(f"line {line}: {col}={value!r} {err}")
                elif col in int_checks or col in dec_checks:
                    type_err, domain_err = (int_checks.get(col) or dec_checks[col])(value)
                    if type_err:
                        c["P05"].add(f"line {line}: {col}={value!r} {type_err}")
                    elif domain_err:
                        c["P06"].add(f"line {line} ({crash_id}): {col}={value!r} {domain_err}")

            damage, direction = row[idx["damage"]], row[idx["street_direction"]]
            if damage and damage not in DAMAGE_LABELS:
                c["P06"].add(f"line {line} ({crash_id}): damage={damage!r} is not a damage_category label (invalid FK)")
            if direction and direction not in STREET_DIRECTIONS:
                c["P06"].add(f"line {line} ({crash_id}): street_direction={direction!r}")
            crash_date, notified = row[idx["crash_date"]], row[idx["date_police_notified"]]
            if crash_date and notified and notified < crash_date:  # ISO text compares like dates
                c["P06"].add(f"line {line} ({crash_id}): police notified before the crash")

            if crash_id:
                if previous_id is not None and crash_id == previous_id:
                    c["P07"].add(f"line {line}: duplicate crash_record_id {crash_id[:20]}...")
                elif previous_id is not None and crash_id < previous_id:
                    c["P07"].add(f"line {line}: id out of order (file must be sorted to prove uniqueness)")
                previous_id = crash_id

    report.clean_rows = rows
    report.rejected_rows = _validate_rejected(rejected_path, c["P10"])

    if rows == 0:
        c["P08"].add("the clean file has no rows")
    if rows != expected_clean:
        c["P08"].add(f"clean file has {rows:,} rows, cleaning reported {expected_clean:,}")
    if report.rejected_rows != expected_rejected:
        c["P08"].add(f"rejected file has {report.rejected_rows:,} rows, cleaning reported {expected_rejected:,}")
    if raw_rows != rows + report.rejected_rows:
        c["P08"].add(f"raw {raw_rows:,} != clean {rows:,} + rejected {report.rejected_rows:,}")
    if raw_rows and report.rejected_rows / raw_rows > max_reject_ratio:
        c["P09"].add(f"{report.rejected_rows:,} of {raw_rows:,} rows rejected "
                     f"({report.rejected_rows / raw_rows:.2%}) - source format change or cleaning bug?")

    _finish(report)
    return report


def _validate_rejected(path: Path, outcome: CheckOutcome) -> int:
    if not path.is_file():
        outcome.add(f"{path} missing")
        return 0
    rows = 0
    with open(path, newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header is None or tuple(header) != REJECTED_COLUMNS:
            outcome.add(f"header {header} != {list(REJECTED_COLUMNS)}")
            return 0
        for row in reader:
            rows += 1
            if len(row) != len(REJECTED_COLUMNS):
                outcome.add(f"line {reader.line_num}: {len(row)} fields")
                continue
            if row[3] not in REJECT_RULES:
                outcome.add(f"line {reader.line_num}: unknown rule {row[3]!r}")
            try:
                json.loads(row[5])
            except ValueError:
                outcome.add(f"line {reader.line_num}: raw_record is not JSON")
    return rows


def _finish(report: ValidationReport) -> None:
    """Log a PASS/FAIL line per check, then raise if anything failed."""
    log.info("Pre-load validation summary:")
    for chk in report.checks:
        if chk.status == "PASS":
            log.info("  [PASS] %s %s", chk.check_id, chk.description)
        else:
            log.error("  [FAIL] %s %s  <- %s problem(s), e.g. %s", chk.check_id, chk.description,
                      f"{chk.failures:,}", chk.examples[0])
    if not report.passed:
        raise PreLoadValidationError(report)
