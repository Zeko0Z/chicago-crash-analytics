import re

import pytest

from scripts.columns import (
    CATEGORICAL_COLUMNS,
    DECIMAL_COLUMNS,
    FLAG_COLUMNS,
    INTEGER_COLUMNS,
    STAGING_SOURCE_COLUMNS,
    TEXT_COLUMNS,
    TIMESTAMP_COLUMNS,
    SchemaDriftError,
    map_header,
)
from tests.conftest import EXPORT_HEADER, ROOT


def test_49_unique_source_columns():
    assert len(STAGING_SOURCE_COLUMNS) == 49
    assert len(set(STAGING_SOURCE_COLUMNS)) == 49


def test_column_list_matches_schema_sql():
    """The Python contract must match staging.crashes_raw in sql/schema.sql (same names, same order)."""
    sql = (ROOT / "sql" / "schema.sql").read_text(encoding="utf-8")
    body = sql.split("CREATE TABLE IF NOT EXISTS staging.crashes_raw (", 1)[1].split("_source_file", 1)[0]
    names = re.findall(r"^\s{4}([a-z_]+)\s+TEXT", body, flags=re.MULTILINE)
    assert tuple(names) == STAGING_SOURCE_COLUMNS


def test_every_column_has_exactly_one_type_group():
    groups = [TIMESTAMP_COLUMNS, INTEGER_COLUMNS, DECIMAL_COLUMNS, FLAG_COLUMNS, CATEGORICAL_COLUMNS, TEXT_COLUMNS]
    flat = [c for g in groups for c in g]
    assert sorted(flat) == sorted(STAGING_SOURCE_COLUMNS)


def test_map_header_by_name_not_position():
    mapping = map_header(EXPORT_HEADER)
    assert mapping.width == 49
    # CRASH_MONTH is in a different position in the export than in the table.
    src = EXPORT_HEADER.index("CRASH_MONTH")
    assert mapping.positions[src] == STAGING_SOURCE_COLUMNS.index("crash_month")


def test_api_alias_and_bom_are_accepted():
    header = ["﻿" + EXPORT_HEADER[0]] + ["PRIVATE_PROPERTY_I" if h == "NOT_RIGHT_OF_WAY_I" else h
                                             for h in EXPORT_HEADER[1:]]
    mapping = map_header(header)
    assert mapping.positions[header.index("PRIVATE_PROPERTY_I")] == STAGING_SOURCE_COLUMNS.index("not_right_of_way_i")
    assert mapping.positions[0] == 0


def test_missing_column_is_rejected():
    with pytest.raises(SchemaDriftError, match="missing columns: location"):
        map_header([h for h in EXPORT_HEADER if h != "LOCATION"])


def test_new_column_is_rejected_unless_ignored():
    header = EXPORT_HEADER + ["NEW_COLUMN"]
    with pytest.raises(SchemaDriftError, match="NEW_COLUMN"):
        map_header(header)
    mapping = map_header(header, ignore_unknown=True)
    assert mapping.ignored == ("NEW_COLUMN",)
    assert mapping.positions[-1] is None


def test_repeated_column_is_rejected():
    with pytest.raises(SchemaDriftError, match="repeated"):
        map_header(EXPORT_HEADER + ["DAMAGE"])
