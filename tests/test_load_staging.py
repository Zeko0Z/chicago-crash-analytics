import csv
import io

import pytest

from scripts.columns import STAGING_SOURCE_COLUMNS, map_header
from scripts.load_staging import COPY_COLUMNS, COPY_SQL, CopyRowStream, LoadError, _guard_row_drop
from tests.conftest import EXPORT_HEADER, make_csv, make_record

TRICKY = {
    "street_name": 'O"BRIEN, "THE" AVE',  # quotes and a comma
    "location": "POINT (-87.6 41.8)",
    "report_type": "   ",  # spaces only: must stay as spaces
    "work_zone_type": "CAFÉ é",  # non-ASCII text
    "road_defect": "LINE1\r\nLINE2",  # line break inside a value
    "lane_cnt": "",  # empty -> NULL
    "damage": "$501 - $1,500",
}


def _rows_from_chunks(chunks):
    text = "".join(chunks)
    return list(csv.reader(io.StringIO(text, newline="")))


def test_copy_statement_lists_49_columns_plus_source_file():
    assert COPY_COLUMNS == STAGING_SOURCE_COLUMNS + ("_source_file",)
    assert "FORMAT csv" in COPY_SQL and "_loaded_at" not in COPY_SQL  # _loaded_at = DEFAULT now()


def test_values_are_copied_unchanged_in_table_order(tmp_path):
    records = [make_record(1, **TRICKY), make_record(2)]
    path = tmp_path / "crashes_test.csv"
    path.write_text(make_csv(records), encoding="utf-8", newline="")
    stream = CopyRowStream(path, map_header(EXPORT_HEADER), "crashes_test.csv", rows_per_chunk=1)
    rows = _rows_from_chunks(stream.chunks())

    assert stream.rows == 2 and len(rows) == 2
    for rec, row in zip(records, rows, strict=True):
        assert row[:49] == [rec[c] for c in STAGING_SOURCE_COLUMNS]  # identical text, table order
        assert row[49] == "crashes_test.csv"


def test_empty_field_is_sent_as_null_and_spaces_are_kept(tmp_path):
    path = tmp_path / "f.csv"
    path.write_text(make_csv([make_record(1, **TRICKY)]), encoding="utf-8", newline="")
    text = "".join(CopyRowStream(path, map_header(EXPORT_HEADER), "f.csv").chunks())
    # lane_cnt is empty -> written as nothing between two commas (COPY reads NULL)
    lane_idx = STAGING_SOURCE_COLUMNS.index("lane_cnt")
    fields_line = next(csv.reader(io.StringIO(text, newline="")))
    assert fields_line[lane_idx] == ""
    assert ",   ," in text  # report_type with three spaces is not trimmed


def test_blank_lines_are_skipped_and_ragged_rows_fail(tmp_path):
    good = make_csv([make_record(1)])
    path = tmp_path / "blank.csv"
    path.write_text(good + "\n" + good.split("\n", 1)[1], encoding="utf-8", newline="")
    stream = CopyRowStream(path, map_header(EXPORT_HEADER), "blank.csv")
    list(stream.chunks())
    assert stream.rows == 2 and stream.blank_lines == 1

    bad = tmp_path / "bad.csv"
    bad.write_text(good + "a,b,c\n", encoding="utf-8", newline="")
    with pytest.raises(LoadError, match="fields"):
        list(CopyRowStream(bad, map_header(EXPORT_HEADER), "bad.csv").chunks())


def test_guard_against_partial_exports():
    _guard_row_drop(previous=0, incoming=10, min_ratio=0.9, force=False)  # first load: fine
    _guard_row_drop(previous=1_000, incoming=950, min_ratio=0.9, force=False)  # normal change
    with pytest.raises(LoadError, match="partial export"):
        _guard_row_drop(previous=1_000_000, incoming=5_000, min_ratio=0.9, force=False)
    _guard_row_drop(previous=1_000_000, incoming=5_000, min_ratio=0.9, force=True)  # explicit override
    with pytest.raises(LoadError, match="no records"):
        _guard_row_drop(previous=10, incoming=0, min_ratio=0.9, force=True)
