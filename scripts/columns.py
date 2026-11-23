"""The column contract between the Chicago CSV export and staging.crashes_raw.

The CSV export uses UPPERCASE headers (for example ``CRASH_RECORD_ID``).
``staging.crashes_raw`` (sql/schema.sql) stores the same 49 columns in lowercase,
all as TEXT, plus two metadata columns added by the pipeline.

We map CSV columns to table columns **by name, not by position**. The column
order of the export is different from the table order (for example CRASH_MONTH
comes right after NUM_UNITS in the export), and the City can reorder columns
at any time. Mapping by name makes the load correct in both cases.
"""

from __future__ import annotations

from dataclasses import dataclass

# The 49 published source columns, in the same order as staging.crashes_raw.
# tests/test_columns.py checks that this list matches sql/schema.sql exactly.
STAGING_SOURCE_COLUMNS: tuple[str, ...] = (
    "crash_record_id",
    "crash_date_est_i",
    "crash_date",
    "posted_speed_limit",
    "traffic_control_device",
    "device_condition",
    "weather_condition",
    "lighting_condition",
    "first_crash_type",
    "trafficway_type",
    "lane_cnt",
    "alignment",
    "roadway_surface_cond",
    "road_defect",
    "report_type",
    "crash_type",
    "intersection_related_i",
    "not_right_of_way_i",
    "hit_and_run_i",
    "damage",
    "date_police_notified",
    "prim_contributory_cause",
    "sec_contributory_cause",
    "street_no",
    "street_direction",
    "street_name",
    "beat_of_occurrence",
    "photos_taken_i",
    "statements_taken_i",
    "dooring_i",
    "work_zone_i",
    "work_zone_type",
    "workers_present_i",
    "num_units",
    "most_severe_injury",
    "injuries_total",
    "injuries_fatal",
    "injuries_incapacitating",
    "injuries_non_incapacitating",
    "injuries_reported_not_evident",
    "injuries_no_indication",
    "injuries_unknown",
    "crash_hour",
    "crash_day_of_week",
    "crash_month",
    "idot_control_no",
    "latitude",
    "longitude",
    "location",
)

# Columns added by the pipeline (not part of the source).
METADATA_COLUMNS: tuple[str, ...] = ("_source_file", "_loaded_at")

# Some source names differ between the CSV export and the JSON API.
# The CSV header NOT_RIGHT_OF_WAY_I is called private_property_i in the API.
HEADER_ALIASES: dict[str, str] = {"private_property_i": "not_right_of_way_i"}

_INDEX: dict[str, int] = {name: i for i, name in enumerate(STAGING_SOURCE_COLUMNS)}

# --------------------------------------------------------------------------
# Expected content of each column. Used ONLY by profiling (read-only checks).
# The raw table keeps everything as TEXT; these groups describe what a value
# *should* look like, so profiling can count the values that do not.
# --------------------------------------------------------------------------
TIMESTAMP_COLUMNS: tuple[str, ...] = ("crash_date", "date_police_notified")

INTEGER_COLUMNS: tuple[str, ...] = (
    "posted_speed_limit",
    "lane_cnt",
    "street_no",
    "beat_of_occurrence",
    "num_units",
    "injuries_total",
    "injuries_fatal",
    "injuries_incapacitating",
    "injuries_non_incapacitating",
    "injuries_reported_not_evident",
    "injuries_no_indication",
    "injuries_unknown",
    "crash_hour",
    "crash_day_of_week",
    "crash_month",
)

DECIMAL_COLUMNS: tuple[str, ...] = ("latitude", "longitude")

# Y/N indicator columns. In the source an empty value usually means "not marked".
FLAG_COLUMNS: tuple[str, ...] = (
    "crash_date_est_i",
    "intersection_related_i",
    "not_right_of_way_i",
    "hit_and_run_i",
    "photos_taken_i",
    "statements_taken_i",
    "dooring_i",
    "work_zone_i",
    "workers_present_i",
)

CATEGORICAL_COLUMNS: tuple[str, ...] = (
    "traffic_control_device",
    "device_condition",
    "weather_condition",
    "lighting_condition",
    "first_crash_type",
    "trafficway_type",
    "alignment",
    "roadway_surface_cond",
    "road_defect",
    "report_type",
    "crash_type",
    "damage",
    "prim_contributory_cause",
    "sec_contributory_cause",
    "street_direction",
    "work_zone_type",
    "most_severe_injury",
)

# Free text / identifiers.
TEXT_COLUMNS: tuple[str, ...] = ("crash_record_id", "street_name", "idot_control_no", "location")


def expected_type(column: str) -> str:
    """Return the expected content type of a source column (for profiling)."""
    if column in TIMESTAMP_COLUMNS:
        return "timestamp"
    if column in INTEGER_COLUMNS:
        return "integer"
    if column in DECIMAL_COLUMNS:
        return "decimal"
    if column in FLAG_COLUMNS:
        return "flag Y/N"
    if column in CATEGORICAL_COLUMNS:
        return "category"
    if column == "location":
        return "point"
    return "text"


class SchemaDriftError(Exception):
    """The CSV header does not match the 49 columns of staging.crashes_raw."""


@dataclass(frozen=True)
class HeaderMapping:
    """How each CSV position maps to a staging column.

    ``positions[i]`` is the index in STAGING_SOURCE_COLUMNS for CSV column ``i``,
    or ``None`` if that CSV column is ignored (only allowed with
    IGNORE_UNKNOWN_COLUMNS=true).
    """

    header: tuple[str, ...]
    positions: tuple[int | None, ...]
    ignored: tuple[str, ...] = ()

    @property
    def width(self) -> int:
        """Number of fields every CSV record must have."""
        return len(self.header)

    def pairs(self) -> list[tuple[int, int]]:
        """(csv_index, staging_index) for every mapped column."""
        return [(src, dst) for src, dst in enumerate(self.positions) if dst is not None]


def normalize_header(name: str) -> str:
    """CRASH_RECORD_ID -> crash_record_id (also removes a UTF-8 BOM and spaces)."""
    return name.replace("﻿", "").strip().lower()


def map_header(header: list[str] | tuple[str, ...], ignore_unknown: bool = False) -> HeaderMapping:
    """Validate a CSV header and build the CSV -> staging column mapping.

    Raises SchemaDriftError when a column is missing, repeated, or unknown.
    We stop instead of guessing, because loading with a wrong mapping would
    put values into the wrong columns or silently drop source data.
    """
    positions: list[int | None] = []
    seen: dict[str, str] = {}
    unknown: list[str] = []
    duplicated: list[str] = []

    for raw_name in header:
        name = normalize_header(raw_name)
        name = HEADER_ALIASES.get(name, name)
        if name in seen:
            duplicated.append(raw_name)
            positions.append(None)
        elif name in _INDEX:
            seen[name] = raw_name
            positions.append(_INDEX[name])
        else:
            unknown.append(raw_name)
            positions.append(None)

    missing = [c for c in STAGING_SOURCE_COLUMNS if c not in seen]

    problems: list[str] = []
    if missing:
        problems.append(f"missing columns: {', '.join(missing)}")
    if duplicated:
        problems.append(f"repeated columns: {', '.join(duplicated)}")
    if unknown and not ignore_unknown:
        problems.append(
            f"new/unknown columns: {', '.join(unknown)} "
            "(add them to staging.crashes_raw and scripts/columns.py, "
            "or set IGNORE_UNKNOWN_COLUMNS=true to skip them)"
        )
    if problems:
        raise SchemaDriftError("CSV header does not match staging.crashes_raw - " + "; ".join(problems))

    return HeaderMapping(header=tuple(header), positions=tuple(positions), ignored=tuple(unknown))
