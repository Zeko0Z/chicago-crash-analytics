"""Shared test helpers. Run all tests from the project root with:  python -m pytest -q"""

from __future__ import annotations

import csv
import io
import sys
import threading
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts.columns import STAGING_SOURCE_COLUMNS  # noqa: E402
from scripts.config import Settings  # noqa: E402

# Export order of the real CSV (differs from the table order, e.g. CRASH_MONTH after NUM_UNITS).
EXPORT_HEADER = [c.upper() for c in STAGING_SOURCE_COLUMNS if c not in ("crash_month", "idot_control_no")]
EXPORT_HEADER.insert(EXPORT_HEADER.index("NUM_UNITS") + 1, "CRASH_MONTH")
EXPORT_HEADER.insert(EXPORT_HEADER.index("CRASH_DAY_OF_WEEK") + 1, "IDOT_CONTROL_NO")


def make_record(i: int, **overrides: str) -> dict[str, str]:
    """A realistic raw record (CSV export formats), keyed by lowercase column name."""
    rec = {c: "" for c in STAGING_SOURCE_COLUMNS}
    rec.update({
        "crash_record_id": f"{i:0128x}",
        "crash_date": "08/18/2023 12:50:00 PM",
        "posted_speed_limit": "30",
        "weather_condition": "CLEAR",
        "lighting_condition": "DAYLIGHT",
        "crash_type": "NO INJURY / DRIVE AWAY",
        "damage": "OVER $1,500",
        "date_police_notified": "08/18/2023 01:15:00 PM",
        "prim_contributory_cause": "UNABLE TO DETERMINE",
        "sec_contributory_cause": "NOT APPLICABLE",
        "street_no": "1398",
        "street_direction": "E",
        "street_name": "53RD ST",
        "beat_of_occurrence": "234",
        "num_units": "2",
        "injuries_total": "0",
        "injuries_fatal": "0",
        "crash_hour": "12",
        "crash_day_of_week": "6",
        "crash_month": "8",
        "latitude": "41.799621325",
        "longitude": "-87.5918270124",
        "location": "POINT (-87.591827012411 41.799621324997)",
    })
    rec.update(overrides)
    return rec


def make_csv(records: list[dict[str, str]], header: list[str] | None = None) -> str:
    header = header or EXPORT_HEADER
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(header)
    for rec in records:
        writer.writerow([rec[h.lower() if h != "PRIVATE_PROPERTY_I" else "not_right_of_way_i"] for h in header])
    return buf.getvalue()


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        db_host="localhost", db_port=5432, db_name="test", db_user="test", db_password="secret",
        raw_data_dir=tmp_path / "raw", log_dir=tmp_path / "logs", profile_output_dir=tmp_path / "docs",
        http_backoff_seconds=0.0, http_max_retries=3, http_read_timeout=10, http_connect_timeout=5,
    )


class FakeSource:
    """Tiny local HTTP server that imitates the Chicago Data Portal endpoints."""

    def __init__(self) -> None:
        self.routes: dict[str, list[tuple[int, str, bytes]]] = {}
        self.hits: dict[str, int] = {}
        source = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                path = self.path.split("?")[0]
                source.hits[path] = source.hits.get(path, 0) + 1
                responses = source.routes.get(path, [(404, "text/plain", b"not found")])
                # Each request takes the next response; the last one repeats.
                status, ctype, body = responses[min(source.hits[path] - 1, len(responses) - 1)]
                self.send_response(status)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args: object) -> None:
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def add(self, path: str, *responses: tuple[int, str, bytes]) -> str:
        self.routes[path] = list(responses)
        return self.base + path

    def close(self) -> None:
        self.server.shutdown()


@pytest.fixture
def fake_source():
    src = FakeSource()
    yield src
    src.close()


@pytest.fixture
def source_settings(settings: Settings, fake_source: FakeSource):
    """Settings pointing at the fake portal, with a valid CSV of 3 records."""
    csv_text = make_csv([make_record(1), make_record(2), make_record(3)])
    url = fake_source.add("/rows.csv", (200, "text/csv; charset=utf-8", csv_text.encode()))
    count_url = fake_source.add("/count.json", (200, "application/json", b'[{"count":"3"}]'))
    meta = ('{"name":"Traffic Crashes - Crashes","rowsUpdatedAt":1795193948,"columns":['
            + ",".join(f'{{"name":"{h}","fieldName":"{h.lower()}"}}' for h in EXPORT_HEADER)
            + ',{"name":"Boundaries - ZIP Codes","fieldName":":@computed_region_rpca_8um6"}]}')
    meta_url = fake_source.add("/meta.json", (200, "application/json", meta.encode()))
    return replace(settings, source_csv_url=url, source_count_url=count_url, source_metadata_url=meta_url), csv_text
