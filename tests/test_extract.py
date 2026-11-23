import hashlib
import json
from dataclasses import replace

import pytest

from scripts.extract import (
    ExtractionError,
    SourceUnavailableError,
    check_source,
    cleanup_old_files,
    download_csv,
    inspect_csv,
    probe_csv_header,
)
from tests.conftest import EXPORT_HEADER, make_csv, make_record


def test_download_saves_untouched_copy(source_settings):
    settings, csv_text = source_settings
    result = download_csv(settings, "20261121T000000Z")
    saved = result.file_path.read_bytes()
    assert saved == csv_text.encode()  # byte-for-byte identical to what the source sent
    assert result.sha256 == hashlib.sha256(saved).hexdigest()
    assert result.records == 3 and result.columns == 49 and result.attempts == 1
    manifest = json.loads((result.file_path.parent / (result.file_path.name + ".manifest.json")).read_text())
    assert manifest["records"] == 3 and manifest["source_url"] == settings.source_csv_url
    assert not list(settings.raw_data_dir.glob("*.part"))


def test_transient_error_is_retried(settings, fake_source):
    body = make_csv([make_record(1)]).encode()
    url = fake_source.add("/flaky.csv", (503, "text/plain", b"busy"), (200, "text/csv", body))
    result = download_csv(replace(settings, source_csv_url=url), "run1")
    assert result.attempts == 2 and result.records == 1


def test_permanent_http_error_is_not_retried(settings, fake_source):
    url = fake_source.add("/missing.csv", (404, "text/plain", b"nope"))
    with pytest.raises(SourceUnavailableError, match="404"):
        download_csv(replace(settings, source_csv_url=url), "run1")
    assert fake_source.hits["/missing.csv"] == 1
    assert not list(settings.raw_data_dir.glob("crashes_*"))


def test_html_error_page_is_rejected(settings, fake_source):
    url = fake_source.add("/maintenance", (200, "text/html", b"<html>maintenance</html>"))
    with pytest.raises(ExtractionError, match="after 3 attempts"):
        download_csv(replace(settings, source_csv_url=url), "run1")


def test_truncated_file_never_becomes_a_landing_file(settings, fake_source):
    body = make_csv([make_record(1), make_record(2)]) + '"abc,only,three,fields\n'
    url = fake_source.add("/broken.csv", (200, "text/csv", body.encode()))
    with pytest.raises(ExtractionError):
        download_csv(replace(settings, source_csv_url=url), "run1")
    assert not list(settings.raw_data_dir.glob("crashes_*"))  # neither .csv nor .part


def test_inspect_counts_records_not_lines(tmp_path):
    # A quoted value with a line break is ONE record spread over two lines.
    rec = make_record(1, street_name="LINE ONE\nLINE TWO")
    path = tmp_path / "x.csv"
    path.write_text(make_csv([rec, make_record(2)]), encoding="utf-8")
    assert inspect_csv(path).records == 2


def test_retention_keeps_newest_files(tmp_path):
    import os
    for i, name in enumerate(("crashes_c.csv", "crashes_a.csv", "crashes_b.csv")):  # oldest -> newest
        (tmp_path / name).write_text("x")
        os.utime(tmp_path / name, (1_000_000 + i, 1_000_000 + i))
    cleanup_old_files(tmp_path, keep=2, current=tmp_path / "crashes_b.csv")
    assert sorted(p.name for p in tmp_path.glob("*.csv")) == ["crashes_a.csv", "crashes_b.csv"]


def test_check_source_reads_count_and_metadata(source_settings):
    settings, _ = source_settings
    status = check_source(settings)
    assert status.reachable and status.source_row_count == 3
    assert len(status.api_columns) == 49  # computed-region column is excluded
    assert status.rows_updated_at == "2026-11-20 16:59 UTC"


def test_check_source_survives_network_error(settings):
    status = check_source(replace(settings, source_count_url="http://127.0.0.1:9/none"))
    assert not status.reachable and "UNREACHABLE" in status.message


def test_probe_header(source_settings):
    settings, _ = source_settings
    assert probe_csv_header(settings) == EXPORT_HEADER
