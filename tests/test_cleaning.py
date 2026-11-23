"""Unit tests for every Phase 3 cleaning rule (scripts/cleaning.py). No database needed."""

from datetime import datetime

import pytest

from scripts.cleaning import (
    CLEAN_COLUMNS,
    FIX_RULES,
    REJECT_RULES,
    Cleaner,
    CleaningStats,
    Rejection,
    group_by_id,
    parse_timestamp,
    source_day_of_week,
    split_duplicates,
    to_csv_value,
)
from tests.conftest import make_record

NOW = datetime(2026, 11, 21, 12, 0, 0)


def clean(**overrides):
    stats = CleaningStats()
    result = Cleaner(stats, NOW).clean(make_record(1, **overrides))
    return result, stats


def test_output_has_the_48_core_columns_and_rules_are_documented():
    result, _ = clean()
    assert set(result) == set(CLEAN_COLUMNS) and len(CLEAN_COLUMNS) == 48
    assert "location" not in CLEAN_COLUMNS  # repeats latitude/longitude, not loaded
    assert all(r.startswith("C0") for r in REJECT_RULES) and all(r.startswith("V") for r in FIX_RULES)


def test_valid_record_is_typed_correctly():
    r, stats = clean()
    assert r["crash_date"] == datetime(2023, 8, 18, 12, 50)
    assert r["date_police_notified"] == datetime(2023, 8, 18, 13, 15)
    assert (r["crash_hour"], r["crash_day_of_week"], r["crash_month"]) == (12, 6, 8)  # Friday = 6
    assert r["posted_speed_limit"] == 30 and r["num_units"] == 2
    assert str(r["latitude"]) == "41.799621" and str(r["longitude"]) == "-87.591827"  # NUMERIC(9,6)
    assert r["hit_and_run_i"] is None  # empty flag stays "not recorded", NOT False
    assert sum(stats.fixes.values()) == 0


# ---- row rejections ------------------------------------------------------------
@pytest.mark.parametrize("overrides,rule", [
    ({"crash_record_id": "   "}, "C01_MISSING_ID"),
    ({"crash_record_id": "x" * 129}, "C02_ID_TOO_LONG"),
    ({"crash_date": ""}, "C05_INVALID_CRASH_DATE"),
    ({"crash_date": "02/30/2020 10:00:00 AM"}, "C05_INVALID_CRASH_DATE"),  # impossible calendar date
    ({"crash_date": "N/A"}, "C05_INVALID_CRASH_DATE"),
    ({"crash_date": "01/01/2099 10:00:00 AM"}, "C06_FUTURE_CRASH_DATE"),
])
def test_rows_that_cannot_be_loaded_are_rejected(overrides, rule):
    result, _ = clean(**overrides)
    assert isinstance(result, Rejection) and result.rule_id == rule


def test_pre_2017_rows_are_kept():
    result, _ = clean(crash_date="03/03/2013 04:48:00 PM", date_police_notified="03/03/2013 05:00:00 PM")
    assert not isinstance(result, Rejection)


# ---- value fixes (row is kept) -----------------------------------------------------------
@pytest.mark.parametrize("column,raw,expected,rule", [
    ("posted_speed_limit", "0", None, "V07_SPEED_ZERO"),
    ("posted_speed_limit", "99", None, "V08_SPEED_INVALID"),
    ("posted_speed_limit", "33", None, "V08_SPEED_INVALID"),
    ("posted_speed_limit", "-5", None, "V06_NEGATIVE_VALUE"),
    ("lane_cnt", "1191625", None, "V09_LANES_IMPLAUSIBLE"),
    ("num_units", "0", None, "V10_UNITS_ZERO"),
    ("num_units", "4.0", 4, "V04_NUMBER_FORMAT"),          # real format in the source
    ("street_no", "1,234", 1234, "V04_NUMBER_FORMAT"),
    ("injuries_fatal", "abc", None, "V05_NOT_A_NUMBER"),
    ("injuries_fatal", "99999", None, "V05_NOT_A_NUMBER"),  # does not fit SMALLINT
    ("injuries_unknown", "-1", None, "V06_NEGATIVE_VALUE"),
    ("hit_and_run_i", "X", None, "V03_FLAG_INVALID"),
    ("street_direction", "X", None, "V15_DIRECTION_INVALID"),
    ("damage", "UNKNOWN DAMAGE", None, "V16_DAMAGE_UNKNOWN"),
    ("weather_condition", "  clear  ", "CLEAR", "V01_WHITESPACE"),
    ("report_type", "   ", None, "V01_WHITESPACE"),
])
def test_invalid_values_are_fixed_not_dropped(column, raw, expected, rule):
    result, stats = clean(**{column: raw})
    assert not isinstance(result, Rejection)  # the crash is kept
    assert result[column] == expected
    assert stats.fixes[rule] == 1


def test_label_case_is_standardised():
    result, stats = clean(weather_condition="Clear")
    assert result["weather_condition"] == "CLEAR" and stats.fixes["V02_LABEL_CASE"] == 1


def test_flags_become_booleans():
    result, _ = clean(hit_and_run_i="Y", dooring_i="N", work_zone_i=" y ")
    assert result["hit_and_run_i"] is True and result["dooring_i"] is False and result["work_zone_i"] is True


@pytest.mark.parametrize("lat,lon", [("0", "0"), ("40.0", "-87.6"), ("41.8", "")])
def test_invalid_coordinates_set_both_to_null(lat, lon):
    result, stats = clean(latitude=lat, longitude=lon)
    assert result["latitude"] is None and result["longitude"] is None
    assert stats.fixes["V11_COORDINATES_INVALID"] == 1


def test_time_parts_are_derived_from_crash_date():
    result, stats = clean(crash_hour="24", crash_day_of_week="", crash_month="13")
    assert (result["crash_hour"], result["crash_day_of_week"], result["crash_month"]) == (12, 6, 8)
    assert stats.fixes["V12_TIME_PARTS_DERIVED"] == 1


def test_police_dates():
    before, s1 = clean(date_police_notified="08/18/2023 11:00:00 AM")
    assert before["date_police_notified"] is None and s1.fixes["V13_POLICE_BEFORE_CRASH"] == 1
    invalid, s2 = clean(date_police_notified="soon")
    assert invalid["date_police_notified"] is None and s2.fixes["V14_POLICE_DATE_INVALID"] == 1


def test_injury_total_derived_only_when_parts_are_complete():
    result, stats = clean(injuries_total="", injuries_fatal="1", injuries_incapacitating="1",
                          injuries_non_incapacitating="0", injuries_reported_not_evident="0")
    assert result["injuries_total"] == 2 and stats.fixes["V17_INJURY_TOTAL_DERIVED"] == 1
    result, _ = clean(injuries_total="", injuries_fatal="")
    assert result["injuries_total"] is None  # not enough information -> stays NULL


# ---- dates ----------------------------------------------------------------------------
def test_parse_timestamp_formats():
    assert parse_timestamp("08/18/2023 12:05:00 AM") == datetime(2023, 8, 18, 0, 5)
    assert parse_timestamp("08/18/2023 12:05:00 PM") == datetime(2023, 8, 18, 12, 5)
    assert parse_timestamp("2023-08-18T12:50:00.000") == datetime(2023, 8, 18, 12, 50)
    assert parse_timestamp("13/45/2023 10:00:00 AM") is None
    assert parse_timestamp(None) is None
    assert source_day_of_week(datetime(2026, 11, 22)) == 1  # Sunday


# ---- duplicates -------------------------------------------------------------------------
def test_duplicates_exact_and_conflicting():
    a = make_record(1)
    exact = dict(a)
    worse = dict(a, lane_cnt="")                    # less complete version
    better = dict(a, lane_cnt="2")                  # most complete -> kept
    rows = [(1, a), (2, exact), (3, worse), (4, better), (5, make_record(2))]
    groups = list(group_by_id(rows))
    assert [len(g) for g in groups] == [4, 1]
    keep, others = split_duplicates(groups[0])
    assert keep[0] == 4
    rules = sorted(r.rule_id for _, _, r in others)
    assert rules == ["C04_DUPLICATE_ID_CONFLICT", "C04_DUPLICATE_ID_CONFLICT", "C04_DUPLICATE_ID_CONFLICT"]
    keep2, others2 = split_duplicates([(1, a), (2, dict(a))])
    assert keep2[0] in (1, 2) and others2[0][2].rule_id == "C03_DUPLICATE_EXACT"


def test_version_with_valid_date_is_preferred():
    good = make_record(1)
    broken = dict(good, crash_date="", lane_cnt="4", report_type="ON SCENE")  # more fields but no date
    keep, _ = split_duplicates([(1, broken), (2, good)])
    assert keep[0] == 2


def test_rows_without_id_are_not_grouped():
    rows = [(1, make_record(1, crash_record_id="")), (2, make_record(1, crash_record_id=""))]
    assert [len(g) for g in group_by_id(rows)] == [1, 1]


def test_csv_serialisation():
    assert to_csv_value(None) == "" and to_csv_value(True) == "true" and to_csv_value(False) == "false"
    assert to_csv_value(datetime(2023, 1, 2, 3, 4, 5)) == "2023-01-02 03:04:05"
