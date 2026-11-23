"""CLEAN (Phase 3): the cleaning rules, applied to one raw crash at a time.

Input : one raw row of staging.crashes_raw (49 TEXT values, never modified).
Output: one clean row for core.crashes, or a rejection with a rule id.

Principles (see DATA_QUALITY.md for every rule with its real-data evidence):
  * Reject a row ONLY when it cannot be loaded or analysed at all:
    no crash_record_id (primary key) or no valid crash_date (every question needs it).
  * Everything else is fixed at VALUE level: an impossible value becomes NULL,
    the rest of the crash is kept. We never drop a row just because it has NULLs.
  * Duplicates of the same crash_record_id: keep the best version, reject the others.
  * Every change is counted per rule, so the cleaning report shows before/after numbers.
  * Rules are deterministic: the same raw snapshot always gives the same clean data.

This module has no database code, so every rule is unit-tested in tests/test_cleaning.py.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from .columns import FLAG_COLUMNS, STAGING_SOURCE_COLUMNS

# ---------------------------------------------------------------------------
# Output contract: the clean CSV = core.crashes columns, with category LABELS
# (the SQL transformation turns labels into dimension foreign keys).
# The source column LOCATION is not loaded: it repeats latitude/longitude.
# ---------------------------------------------------------------------------
CLEAN_COLUMNS: tuple[str, ...] = (
    "crash_record_id", "crash_date", "crash_date_est_i", "date_police_notified",
    "crash_hour", "crash_day_of_week", "crash_month",
    "weather_condition", "lighting_condition", "roadway_surface_cond", "first_crash_type",
    "prim_contributory_cause", "sec_contributory_cause", "damage",
    "crash_type", "report_type", "traffic_control_device", "device_condition", "trafficway_type",
    "alignment", "road_defect", "most_severe_injury", "work_zone_type",
    "posted_speed_limit", "lane_cnt", "num_units",
    "intersection_related_i", "not_right_of_way_i", "hit_and_run_i", "photos_taken_i",
    "statements_taken_i", "dooring_i", "work_zone_i", "workers_present_i",
    "injuries_total", "injuries_fatal", "injuries_incapacitating", "injuries_non_incapacitating",
    "injuries_reported_not_evident", "injuries_no_indication", "injuries_unknown",
    "street_no", "street_direction", "street_name", "beat_of_occurrence",
    "latitude", "longitude", "idot_control_no",
)

# Category labels: trimmed, spaces collapsed, UPPER case (one spelling per category).
LABEL_COLUMNS: tuple[str, ...] = (
    "weather_condition", "lighting_condition", "roadway_surface_cond", "first_crash_type",
    "prim_contributory_cause", "sec_contributory_cause", "damage",
    "crash_type", "report_type", "traffic_control_device", "device_condition", "trafficway_type",
    "alignment", "road_defect", "most_severe_injury", "work_zone_type", "street_name",
)
# Free text where case is kept (identifiers).
PLAIN_TEXT_COLUMNS: tuple[str, ...] = ("idot_control_no",)

INJURY_COLUMNS: tuple[str, ...] = (
    "injuries_total", "injuries_fatal", "injuries_incapacitating", "injuries_non_incapacitating",
    "injuries_reported_not_evident", "injuries_no_indication", "injuries_unknown",
)
INTEGER_COLUMNS: tuple[str, ...] = ("posted_speed_limit", "lane_cnt", "num_units", *INJURY_COLUMNS,
                                    "street_no", "beat_of_occurrence")
SMALLINT_MAX = 32767
INTEGER_MAX = 2_147_483_647
WIDE_INTEGER_COLUMNS = ("lane_cnt", "street_no")  # INTEGER in core; all other numbers are SMALLINT

DAMAGE_LABELS = frozenset({"$500 OR LESS", "$501 - $1,500", "OVER $1,500"})
STREET_DIRECTIONS = frozenset({"N", "S", "E", "W"})
# Approximate Chicago bounding box (same box as Phase 1/2 checks).
LAT_MIN, LAT_MAX, LON_MIN, LON_MAX = Decimal("41.6"), Decimal("42.1"), Decimal("-88.0"), Decimal("-87.5")
MAX_ID_LENGTH = 128  # core.crashes.crash_record_id is VARCHAR(128)

# ---------------------------------------------------------------------------
# Rule catalogue (ids are used in logs, reports, staging.crashes_rejected, DATA_QUALITY.md)
# ---------------------------------------------------------------------------
REJECT_RULES: dict[str, str] = {
    "C01_MISSING_ID": "crash_record_id is empty - the row has no primary key",
    "C02_ID_TOO_LONG": "crash_record_id longer than 128 characters - cannot be a valid id",
    "C03_DUPLICATE_EXACT": "exact copy of another row with the same crash_record_id (removed)",
    "C04_DUPLICATE_ID_CONFLICT": "same crash_record_id as a better version of the crash (older/less complete version)",
    "C05_INVALID_CRASH_DATE": "crash_date is missing or not a real date - required by every question",
    "C06_FUTURE_CRASH_DATE": "crash_date is in the future - impossible",
}
FIX_RULES: dict[str, str] = {
    "V01_WHITESPACE": "leading/trailing/double spaces removed; spaces-only value -> NULL",
    "V02_LABEL_CASE": "category label converted to UPPER case",
    "V03_FLAG_INVALID": "Y/N flag with another value -> NULL",
    "V04_NUMBER_FORMAT": "whole number written as '4.0' or '1,234' -> 4 / 1234",
    "V05_NOT_A_NUMBER": "text that is not a valid number for the column -> NULL",
    "V06_NEGATIVE_VALUE": "negative count, speed, lane count or street number -> NULL",
    "V07_SPEED_ZERO": "posted_speed_limit 0 means 'not recorded' -> NULL",
    "V08_SPEED_INVALID": "posted_speed_limit not a multiple of 5 between 5 and 70 -> NULL",
    "V09_LANES_IMPLAUSIBLE": "lane_cnt above 12 -> NULL",
    "V10_UNITS_ZERO": "num_units 0 (a crash has at least one unit) -> NULL",
    "V11_COORDINATES_INVALID": "latitude/longitude 0 or outside Chicago -> both NULL",
    "V12_TIME_PARTS_DERIVED": "crash_hour/day_of_week/month recomputed from crash_date (missing or different)",
    "V13_POLICE_BEFORE_CRASH": "date_police_notified earlier than crash_date -> NULL",
    "V14_POLICE_DATE_INVALID": "date_police_notified not a real date -> NULL",
    "V15_DIRECTION_INVALID": "street_direction not N/S/E/W -> NULL",
    "V16_DAMAGE_UNKNOWN": "damage not one of the 3 official bands -> NULL",
    "V17_INJURY_TOTAL_DERIVED": "injuries_total missing but its 4 parts present -> total = sum of parts",
}

_INT_RE = re.compile(r"[+-]?\d+")
_DEC_INT_RE = re.compile(r"[+-]?\d+\.0+")
_THOUSANDS_RE = re.compile(r"[+-]?\d{1,3}(,\d{3})+")
_DECIMAL_RE = re.compile(r"[+-]?\d+(\.\d+)?")
_MDY_RE = re.compile(r"(\d{2})/(\d{2})/(\d{4}) (\d{2}):(\d{2}):(\d{2}) (AM|PM)")
_ISO_FORMATS = ("%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M")
_SIX_DECIMALS = Decimal("0.000001")


# ---------------------------------------------------------------------------
# Statistics: everything the cleaning report needs
# ---------------------------------------------------------------------------
@dataclass
class CleaningStats:
    raw_rows: int = 0
    clean_rows: int = 0
    rejected: Counter = field(default_factory=Counter)          # rule -> rows rejected
    fixes: Counter = field(default_factory=Counter)             # rule -> values changed
    fixes_by_column: Counter = field(default_factory=Counter)   # (rule, column) -> values changed
    raw_filled: Counter = field(default_factory=Counter)        # column -> non-empty raw values (kept rows)
    clean_filled: Counter = field(default_factory=Counter)      # column -> non-NULL clean values

    @property
    def rejected_rows(self) -> int:
        return sum(self.rejected.values())

    @property
    def duplicate_rows_removed(self) -> int:
        return self.rejected["C03_DUPLICATE_EXACT"] + self.rejected["C04_DUPLICATE_ID_CONFLICT"]

    def fix(self, rule: str, column: str) -> None:
        self.fixes[rule] += 1
        self.fixes_by_column[(rule, column)] += 1

    def as_dict(self) -> dict:
        return {
            "raw_rows": self.raw_rows,
            "clean_rows": self.clean_rows,
            "rejected_rows": self.rejected_rows,
            "duplicate_rows_removed": self.duplicate_rows_removed,
            "rejected_by_rule": dict(sorted(self.rejected.items())),
            "values_changed_by_rule": dict(sorted(self.fixes.items())),
            "values_changed_by_rule_and_column": {
                f"{r}|{c}": n for (r, c), n in sorted(self.fixes_by_column.items())},
            "raw_non_empty_by_column": dict(sorted(self.raw_filled.items())),
            "clean_non_null_by_column": dict(sorted(self.clean_filled.items())),
        }


@dataclass(frozen=True)
class Rejection:
    rule_id: str
    reason: str


# ---------------------------------------------------------------------------
# Small parsers (pure functions)
# ---------------------------------------------------------------------------
def normalize_space(value: str | None) -> str | None:
    """'  A   B ' -> 'A B'; '' or spaces only -> None. Also removes tabs and line breaks."""
    if value is None:
        return None
    text = " ".join(value.split())
    return text or None


def parse_timestamp(value: str | None) -> datetime | None:
    """Parse the CSV export format 'MM/DD/YYYY HH:MI:SS AM' (and ISO as a fallback).

    Returns None for empty text, other formats and impossible dates such as 02/30/2020.
    """
    if value is None:
        return None
    text = value.strip()
    m = _MDY_RE.fullmatch(text)
    try:
        if m:  # fast path for 1.1 M rows: no strptime
            month, day, year, hour, minute, second, ampm = m.groups()
            h = int(hour)
            if not 1 <= h <= 12:
                return None
            h = (h % 12) + (12 if ampm == "PM" else 0)
            return datetime(int(year), int(month), int(day), h, int(minute), int(second))
        for fmt in _ISO_FORMATS:
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
    except ValueError:  # e.g. day 30 in February
        return None
    return None


def format_timestamp(value: datetime) -> str:
    return value.strftime("%Y-%m-%d %H:%M:%S")


def source_day_of_week(value: datetime) -> int:
    """Source coding: 1 = Sunday ... 7 = Saturday (Python: Monday = 0)."""
    return (value.weekday() + 1) % 7 + 1


# ---------------------------------------------------------------------------
# The cleaner
# ---------------------------------------------------------------------------
class Cleaner:
    """Applies all value rules to one raw record. `now` = run time, for the future-date rule."""

    def __init__(self, stats: CleaningStats, now: datetime) -> None:
        self.stats = stats
        self.now = now

    # ---- helpers that count every change ------------------------------------
    def _text(self, raw: dict[str, str | None], col: str, upper: bool) -> str | None:
        original = raw.get(col)
        value = normalize_space(original)
        if original and value != original:  # '' -> NULL is the normal empty value, not a fix
            self.stats.fix("V01_WHITESPACE", col)
        if upper and value is not None and value != value.upper():
            value = value.upper()
            self.stats.fix("V02_LABEL_CASE", col)
        return value

    def _int(self, raw: dict[str, str | None], col: str) -> int | None:
        text = normalize_space(raw.get(col))
        if text is None:
            return None
        if _INT_RE.fullmatch(text):
            value = int(text)
        elif _DEC_INT_RE.fullmatch(text):
            value = int(text.split(".")[0])
            self.stats.fix("V04_NUMBER_FORMAT", col)
        elif _THOUSANDS_RE.fullmatch(text):
            value = int(text.replace(",", ""))
            self.stats.fix("V04_NUMBER_FORMAT", col)
        else:
            self.stats.fix("V05_NOT_A_NUMBER", col)
            return None
        limit = INTEGER_MAX if col in WIDE_INTEGER_COLUMNS else SMALLINT_MAX
        if abs(value) > limit:
            self.stats.fix("V05_NOT_A_NUMBER", col)  # cannot be stored in the core column type
            return None
        if value < 0:
            self.stats.fix("V06_NEGATIVE_VALUE", col)
            return None
        return value

    def _decimal(self, raw: dict[str, str | None], col: str) -> Decimal | None:
        text = normalize_space(raw.get(col))
        if text is None:
            return None
        if not _DECIMAL_RE.fullmatch(text):
            self.stats.fix("V05_NOT_A_NUMBER", col)
            return None
        try:
            return Decimal(text).quantize(_SIX_DECIMALS, rounding=ROUND_HALF_UP)  # NUMERIC(9,6)
        except InvalidOperation:
            self.stats.fix("V05_NOT_A_NUMBER", col)
            return None

    def _flag(self, raw: dict[str, str | None], col: str) -> bool | None:
        text = normalize_space(raw.get(col))
        if text is None:
            return None  # empty flag = "not recorded", NOT "No"
        text = text.upper()
        if text == "Y":
            return True
        if text == "N":
            return False
        self.stats.fix("V03_FLAG_INVALID", col)
        return None

    # ---- the record ----------------------------------------------------------
    def clean(self, raw: dict[str, str | None]) -> dict[str, object] | Rejection:
        crash_id = normalize_space(raw.get("crash_record_id"))
        if crash_id is None:
            return Rejection("C01_MISSING_ID", REJECT_RULES["C01_MISSING_ID"])
        if len(crash_id) > MAX_ID_LENGTH:
            return Rejection("C02_ID_TOO_LONG", REJECT_RULES["C02_ID_TOO_LONG"])

        crash_date = parse_timestamp(raw.get("crash_date"))
        if crash_date is None:
            return Rejection("C05_INVALID_CRASH_DATE",
                             f"crash_date {raw.get('crash_date')!r} is missing or not a real date")
        if crash_date > self.now:
            return Rejection("C06_FUTURE_CRASH_DATE", f"crash_date {raw.get('crash_date')!r} is in the future")

        out: dict[str, object] = {"crash_record_id": crash_id, "crash_date": crash_date}

        # Time parts are DERIVED from crash_date: always present and always consistent.
        derived = {"crash_hour": crash_date.hour, "crash_day_of_week": source_day_of_week(crash_date),
                   "crash_month": crash_date.month}
        if any(self._int_quiet(raw.get(col)) != val for col, val in derived.items()):
            self.stats.fix("V12_TIME_PARTS_DERIVED", "crash_hour/day_of_week/month")
        out.update(derived)

        # Dates
        notified_text = raw.get("date_police_notified")
        notified = parse_timestamp(notified_text)
        if notified is None and normalize_space(notified_text) is not None:
            self.stats.fix("V14_POLICE_DATE_INVALID", "date_police_notified")
        elif notified is not None and notified < crash_date:
            self.stats.fix("V13_POLICE_BEFORE_CRASH", "date_police_notified")
            notified = None
        out["date_police_notified"] = notified

        # Text and category labels
        for col in LABEL_COLUMNS:
            out[col] = self._text(raw, col, upper=True)
        for col in PLAIN_TEXT_COLUMNS:
            out[col] = self._text(raw, col, upper=False)
        if out["damage"] is not None and out["damage"] not in DAMAGE_LABELS:
            self.stats.fix("V16_DAMAGE_UNKNOWN", "damage")
            out["damage"] = None
        direction = self._text(raw, "street_direction", upper=True)
        if direction is not None and direction not in STREET_DIRECTIONS:
            self.stats.fix("V15_DIRECTION_INVALID", "street_direction")
            direction = None
        out["street_direction"] = direction

        # Y/N flags -> boolean
        for col in FLAG_COLUMNS:
            out[col] = self._flag(raw, col)

        # Whole numbers
        for col in INTEGER_COLUMNS:
            out[col] = self._int(raw, col)
        speed = out["posted_speed_limit"]
        if speed == 0:
            self.stats.fix("V07_SPEED_ZERO", "posted_speed_limit")
            out["posted_speed_limit"] = None
        elif speed is not None and not (5 <= speed <= 70 and speed % 5 == 0):
            self.stats.fix("V08_SPEED_INVALID", "posted_speed_limit")
            out["posted_speed_limit"] = None
        if out["lane_cnt"] is not None and out["lane_cnt"] > 12:
            self.stats.fix("V09_LANES_IMPLAUSIBLE", "lane_cnt")
            out["lane_cnt"] = None
        if out["num_units"] == 0:
            self.stats.fix("V10_UNITS_ZERO", "num_units")
            out["num_units"] = None
        parts = [out[c] for c in ("injuries_fatal", "injuries_incapacitating",
                                  "injuries_non_incapacitating", "injuries_reported_not_evident")]
        if out["injuries_total"] is None and all(p is not None for p in parts):
            out["injuries_total"] = sum(parts)  # type: ignore[arg-type]
            self.stats.fix("V17_INJURY_TOTAL_DERIVED", "injuries_total")

        # Coordinates (LOCATION is not loaded: it repeats these two values)
        lat, lon = self._decimal(raw, "latitude"), self._decimal(raw, "longitude")
        if lat is not None and lon is not None:
            if not (LAT_MIN <= lat <= LAT_MAX and LON_MIN <= lon <= LON_MAX):
                self.stats.fix("V11_COORDINATES_INVALID", "latitude/longitude")
                lat = lon = None
        elif (lat is None) != (lon is None):  # only one of the two -> unusable
            self.stats.fix("V11_COORDINATES_INVALID", "latitude/longitude")
            lat = lon = None
        out["latitude"], out["longitude"] = lat, lon
        return out

    @staticmethod
    def _int_quiet(text: str | None) -> int | None:
        """Parse a whole number without counting anything (used for comparisons)."""
        text = normalize_space(text)
        if text is None:
            return None
        if _INT_RE.fullmatch(text):
            return int(text)
        if _DEC_INT_RE.fullmatch(text):
            return int(text.split(".")[0])
        return None


# ---------------------------------------------------------------------------
# Duplicates
# ---------------------------------------------------------------------------
def _completeness(raw: dict[str, str | None]) -> int:
    return sum(1 for c in STAGING_SOURCE_COLUMNS if normalize_space(raw.get(c)) is not None)


def version_rank(raw: dict[str, str | None]) -> tuple:
    """Which version of a duplicated crash_record_id to keep (highest rank wins):
    1. a valid crash_date, 2. the most filled-in fields, 3. the latest police notification,
    4. the raw values themselves (only to make the choice deterministic)."""
    notified = parse_timestamp(raw.get("date_police_notified")) or datetime.min
    return (parse_timestamp(raw.get("crash_date")) is not None, _completeness(raw), notified,
            tuple(raw.get(c) or "" for c in STAGING_SOURCE_COLUMNS))


def group_by_id(rows: Iterable[tuple[int, dict[str, str | None]]]) -> Iterator[list[tuple[int, dict]]]:
    """Group consecutive rows with the same (trimmed) crash_record_id.

    The raw rows are read ORDER BY btrim(crash_record_id), so all copies of an id are
    next to each other - duplicates are found with constant memory. Rows without an id
    are returned one by one (each will be rejected by rule C01).
    """
    group: list[tuple[int, dict]] = []
    current: str | None = None
    for item in rows:
        key = normalize_space(item[1].get("crash_record_id"))
        if key is None:
            if group:
                yield group
                group, current = [], None
            yield [item]
            continue
        if group and key != current:
            yield group
            group = []
        group.append(item)
        current = key
    if group:
        yield group


def split_duplicates(group: list[tuple[int, dict]]) -> tuple[tuple[int, dict], list[tuple[int, dict, Rejection]]]:
    """Return (row to keep, [(row number, row, rejection) for the other copies])."""
    if len(group) == 1:
        return group[0], []
    keep = max(group, key=lambda item: version_rank(item[1]))
    keep_values = tuple(keep[1].get(c) for c in STAGING_SOURCE_COLUMNS)
    others = []
    for item in group:
        if item is keep:
            continue
        same = tuple(item[1].get(c) for c in STAGING_SOURCE_COLUMNS) == keep_values
        rule = "C03_DUPLICATE_EXACT" if same else "C04_DUPLICATE_ID_CONFLICT"
        others.append((item[0], item[1], Rejection(rule, REJECT_RULES[rule])))
    return keep, others


# ---------------------------------------------------------------------------
# Serialisation for the clean CSV (read by PostgreSQL COPY)
# ---------------------------------------------------------------------------
def to_csv_value(value: object) -> str:
    """None -> '' (COPY reads NULL), bool -> true/false, datetime -> ISO, rest -> str."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, datetime):
        return format_timestamp(value)
    return str(value)
