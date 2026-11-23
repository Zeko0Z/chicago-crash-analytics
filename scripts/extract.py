"""EXTRACT: download the official CSV export into the raw landing zone (data/raw).

Why the CSV export and not the paged JSON API?
  * One HTTP request returns the full dataset (~1.1 M rows). The JSON API would
    need more than 1,100 pages of 1,000 rows, and the dataset can change
    between pages (it is updated daily), so pages can skip or repeat rows.
  * The CSV export is the publisher's own file format. We save it byte for
    byte, so data/raw holds an untouched copy of the source.
  * The JSON API changes the representation: empty fields are left out of the
    records, LOCATION becomes a nested GeoJSON object, dates use another format,
    and one column has a different name (private_property_i).
  * PostgreSQL COPY reads CSV natively, which is the fastest way to bulk-load.

We still use two small JSON API calls before the download (pre-flight):
the current row count and the dataset metadata (column list, last update).

Memory use stays small: the response is streamed to disk in 1 MB chunks and
the file is validated record by record - the dataset is never held in RAM.
"""

from __future__ import annotations

import csv
import hashlib
import json
import logging
import os
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import __version__
from .columns import HeaderMapping, SchemaDriftError, map_header
from .config import Settings
from .logger import fmt_bytes, fmt_duration, fmt_int

log = logging.getLogger("extract")

CHUNK_SIZE = 1024 * 1024  # 1 MB per write
PROGRESS_EVERY_BYTES = 50 * 1024 * 1024  # log progress every 50 MB
RETRYABLE_STATUS = {408, 429, 500, 502, 503, 504}
USER_AGENT = f"chicago-crash-analytics-ingestion/{__version__} (university data engineering project)"


class ExtractionError(Exception):
    """The download failed or the downloaded file is not a valid CSV."""


class SourceUnavailableError(ExtractionError):
    """The source answered with a permanent error (e.g. 403/404) - retrying will not help."""


@dataclass
class SourceStatus:
    """Result of the light pre-flight checks against the Socrata API."""

    reachable: bool = False
    message: str = "not checked"
    source_row_count: int | None = None
    dataset_name: str | None = None
    rows_updated_at: str | None = None
    api_columns: list[str] = field(default_factory=list)


@dataclass
class CsvInspection:
    header: list[str]
    records: int
    blank_lines: int


@dataclass
class ExtractResult:
    source_url: str
    file_path: Path
    file_name: str
    bytes: int
    sha256: str
    records: int
    columns: int
    http_status: int
    content_type: str
    attempts: int
    started_at: str
    finished_at: str
    duration_seconds: float

    def to_manifest(self) -> dict:
        data = asdict(self)
        data["file_path"] = str(self.file_path)
        return data


# --------------------------------------------------------------------------
# HTTP session
# --------------------------------------------------------------------------
def build_session(settings: Settings, retries: int = 0) -> requests.Session:
    """requests.Session with our User-Agent, optional app token and retries.

    ``retries`` is used for the small API calls. The big download uses
    retries=0 here, because a broken *stream* is retried by our own loop in
    download_csv() (urllib3 cannot retry a body that is already half read).
    """
    session = requests.Session()
    session.headers.update({"User-Agent": USER_AGENT})
    if settings.socrata_app_token:
        # Optional free token from the portal: higher rate limits. Never hardcoded.
        session.headers["X-App-Token"] = settings.socrata_app_token
    retry = Retry(
        total=retries,
        connect=retries,
        read=retries,
        status=retries,
        backoff_factor=1.0,
        status_forcelist=sorted(RETRYABLE_STATUS),
        allowed_methods=frozenset({"GET", "HEAD"}),
        respect_retry_after_header=True,
        raise_on_status=False,
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount("https://", adapter)
    session.mount("http://", adapter)
    return session


# --------------------------------------------------------------------------
# Pre-flight: is the source up, how many rows, which columns?
# --------------------------------------------------------------------------
def check_source(settings: Settings) -> SourceStatus:
    """Call the JSON API for the row count and the dataset metadata.

    These calls are small and never fatal: if they fail we log a warning and
    the real download (which has its own retries) decides the outcome.
    """
    status = SourceStatus()
    timeout = (settings.http_connect_timeout, 60)
    with build_session(settings, retries=2) as session:
        try:
            resp = session.get(settings.source_count_url, timeout=timeout)
            resp.raise_for_status()
            status.source_row_count = int(resp.json()[0]["count"])
            status.reachable = True
            status.message = f"REACHABLE (HTTP {resp.status_code})"
            log.info("Source API reachable: HTTP %s, source reports %s rows", resp.status_code,
                     fmt_int(status.source_row_count))
        except (requests.RequestException, ValueError, KeyError, IndexError, TypeError) as exc:
            status.message = f"UNREACHABLE ({type(exc).__name__}: {exc})"
            log.warning("Source row-count check failed: %s", status.message)
            return status

        try:
            resp = session.get(settings.source_metadata_url, timeout=timeout)
            resp.raise_for_status()
            meta = resp.json()
            status.dataset_name = meta.get("name")
            updated = meta.get("rowsUpdatedAt")
            if isinstance(updated, (int, float)):
                status.rows_updated_at = datetime.fromtimestamp(updated, tz=timezone.utc).strftime(
                    "%Y-%m-%d %H:%M UTC")
            # Visible source columns. Hidden "computed region" columns start with ':'.
            status.api_columns = [
                c.get("name", "") for c in meta.get("columns", [])
                if not str(c.get("fieldName", "")).startswith(":")
            ]
            log.info("Dataset: %s | %d published columns | last updated %s",
                     status.dataset_name, len(status.api_columns), status.rows_updated_at)
        except (requests.RequestException, ValueError, AttributeError) as exc:
            log.warning("Metadata check failed (not fatal): %s: %s", type(exc).__name__, exc)
            return status

    # Early schema-drift warning, before we download hundreds of MB.
    if status.api_columns:
        try:
            map_header(status.api_columns, ignore_unknown=settings.ignore_unknown_columns)
            log.info("Published columns match staging.crashes_raw (49 columns)")
        except SchemaDriftError as exc:
            log.warning("Metadata suggests schema drift: %s", exc)
    return status


def probe_csv_header(settings: Settings) -> list[str]:
    """Open the CSV export, read only the header line, then close the connection."""
    timeout = (settings.http_connect_timeout, settings.http_read_timeout)
    with build_session(settings, retries=2) as session:
        with session.get(settings.source_csv_url, stream=True, timeout=timeout) as resp:
            resp.raise_for_status()
            first_line = next(resp.iter_lines(chunk_size=8192), b"")
    text = first_line.decode("utf-8-sig") if isinstance(first_line, bytes) else first_line
    return next(csv.reader([text]))


# --------------------------------------------------------------------------
# Download
# --------------------------------------------------------------------------
def download_csv(settings: Settings, run_id: str) -> ExtractResult:
    """Stream the CSV export to data/raw/crashes_<run_id>.csv and validate it.

    Safety rules:
      * the data is written to a ``.part`` file first, and renamed only after
        the download is complete AND the CSV structure is valid - so a broken
        download never looks like a good file;
      * network errors, timeouts and HTTP 408/429/5xx are retried with
        exponential back-off; HTTP 4xx errors such as 403/404 are not retried.
    """
    raw_dir = settings.raw_data_dir
    raw_dir.mkdir(parents=True, exist_ok=True)
    final_path = raw_dir / f"crashes_{run_id}.csv"
    part_path = final_path.with_name(final_path.name + ".part")

    url = settings.source_csv_url
    timeout = (settings.http_connect_timeout, settings.http_read_timeout)
    started = datetime.now(timezone.utc)
    t0 = time.monotonic()
    log.info("Source URL: %s", url)
    log.info("Saving to: %s", final_path)

    last_error: Exception | None = None
    http_status, content_type, total_bytes, digest = 0, "", 0, ""
    attempt = 0
    session = build_session(settings, retries=0)
    try:
        for attempt in range(1, settings.http_max_retries + 1):
            log.info("Download attempt %d/%d ...", attempt, settings.http_max_retries)
            try:
                http_status, content_type, total_bytes, digest = _stream_to_file(session, url, timeout, part_path)
                last_error = None
                break
            except SourceUnavailableError:
                _remove_quietly(part_path)
                raise
            except (requests.ConnectionError, requests.Timeout, requests.exceptions.ChunkedEncodingError,
                    requests.exceptions.ContentDecodingError, _RetryableHTTPError, ExtractionError) as exc:
                last_error = exc
                _remove_quietly(part_path)
                if attempt < settings.http_max_retries:
                    wait = settings.http_backoff_seconds * (2 ** (attempt - 1))
                    log.warning("Attempt %d failed: %s: %s -> retrying in %.0fs", attempt,
                                type(exc).__name__, exc, wait)
                    time.sleep(wait)
                else:
                    log.error("Attempt %d failed: %s: %s", attempt, type(exc).__name__, exc)
    finally:
        session.close()

    if last_error is not None:
        raise ExtractionError(
            f"Download failed after {settings.http_max_retries} attempts: {type(last_error).__name__}: {last_error}"
        ) from last_error

    # Validate the structure of the complete file before we trust it.
    log.info("Download complete: %s, sha256=%s...", fmt_bytes(total_bytes), digest[:16])
    log.info("Validating CSV structure (header + every record) ...")
    try:
        inspection = inspect_csv(part_path)
        map_header(inspection.header, ignore_unknown=settings.ignore_unknown_columns)
    except Exception:
        _remove_quietly(part_path)
        raise

    os.replace(part_path, final_path)  # atomic rename: the file appears only when it is good
    finished = datetime.now(timezone.utc)
    result = ExtractResult(
        source_url=url,
        file_path=final_path,
        file_name=final_path.name,
        bytes=total_bytes,
        sha256=digest,
        records=inspection.records,
        columns=len(inspection.header),
        http_status=http_status,
        content_type=content_type,
        attempts=attempt,
        started_at=started.isoformat(timespec="seconds"),
        finished_at=finished.isoformat(timespec="seconds"),
        duration_seconds=round(time.monotonic() - t0, 1),
    )
    _write_manifest(result)
    log.info("Extraction SUCCESS: %s records, %d columns, %s in %s",
             fmt_int(result.records), result.columns, fmt_bytes(result.bytes), fmt_duration(result.duration_seconds))
    if inspection.blank_lines:
        log.warning("File contains %d blank line(s); they are not records and are skipped", inspection.blank_lines)

    cleanup_old_files(raw_dir, keep=settings.raw_keep_files, current=final_path)
    return result


class _RetryableHTTPError(Exception):
    """HTTP status that is worth retrying (408, 429, 5xx)."""


def _stream_to_file(session: requests.Session, url: str, timeout: tuple[int, int],
                    part_path: Path) -> tuple[int, str, int, str]:
    """One download attempt. Returns (http_status, content_type, bytes, sha256)."""
    with session.get(url, stream=True, timeout=timeout, headers={"Accept": "text/csv"}) as resp:
        if resp.status_code in RETRYABLE_STATUS:
            raise _RetryableHTTPError(f"HTTP {resp.status_code} {resp.reason}")
        if resp.status_code >= 400:
            raise SourceUnavailableError(f"HTTP {resp.status_code} {resp.reason} for {url}")

        content_type = resp.headers.get("Content-Type", "")
        log.info("Source connection OK: HTTP %s, Content-Type=%s", resp.status_code, content_type or "n/a")
        if "html" in content_type.lower():
            # An HTML page instead of CSV usually means an error or maintenance page.
            raise ExtractionError(f"Expected CSV but the source returned {content_type}")

        # Content-Length is only comparable when the body is not compressed
        # (requests transparently un-gzips the stream for us).
        compressed = resp.headers.get("Content-Encoding", "").lower() in {"gzip", "deflate", "br"}
        length = resp.headers.get("Content-Length", "")
        expected = int(length) if length.isdigit() and not compressed else None
        sha = hashlib.sha256()
        written = 0
        next_report = PROGRESS_EVERY_BYTES
        t0 = time.monotonic()
        with open(part_path, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=CHUNK_SIZE):
                if not chunk:
                    continue
                fh.write(chunk)
                sha.update(chunk)
                written += len(chunk)
                if written >= next_report:
                    speed = written / max(time.monotonic() - t0, 0.001)
                    pct = f" ({written / expected:.0%})" if expected else ""
                    log.info("  downloaded %s%s at %s/s", fmt_bytes(written), pct, fmt_bytes(int(speed)))
                    next_report += PROGRESS_EVERY_BYTES

        if written == 0:
            raise ExtractionError("The source returned an empty response")
        if expected is not None and written < expected:
            raise ExtractionError(f"Incomplete download: {written} of {expected} bytes")
        return resp.status_code, content_type, written, sha.hexdigest()


# --------------------------------------------------------------------------
# CSV validation (streaming - constant memory)
# --------------------------------------------------------------------------
def inspect_csv(path: Path) -> CsvInspection:
    """Count records and check that every record has as many fields as the header.

    A record can span several lines (a quoted value may contain a line break),
    so we count with the csv module, not by counting lines.
    """
    records = 0
    blank = 0
    bad: list[int] = []
    try:
        with open(path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if not header:
                raise ExtractionError("The CSV file has no header row")
            width = len(header)
            for row in reader:
                if not row:
                    blank += 1
                    continue
                if len(row) != width:
                    bad.append(reader.line_num)
                    continue
                records += 1
    except UnicodeDecodeError as exc:
        raise ExtractionError(f"The file is not valid UTF-8 text: {exc}") from exc
    except csv.Error as exc:
        raise ExtractionError(f"CSV parsing error: {exc}") from exc

    if bad:
        raise ExtractionError(
            f"{len(bad)} record(s) do not have {width} fields (first at line(s) {bad[:5]}). "
            "The file is truncated or corrupt."
        )
    if records == 0:
        raise ExtractionError("The CSV file contains a header but no records")
    return CsvInspection(header=header, records=records, blank_lines=blank)


def read_header(path: Path) -> list[str]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        header = next(csv.reader(fh), None)
    if not header:
        raise ExtractionError(f"{path.name} has no header row")
    return header


def validate_existing_file(path: Path, settings: Settings) -> tuple[CsvInspection, HeaderMapping]:
    """Used by `load --file`: validate a landing file that was downloaded earlier."""
    if not path.is_file():
        raise ExtractionError(f"File not found: {path}")
    log.info("Validating landing file %s (%s) ...", path.name, fmt_bytes(path.stat().st_size))
    inspection = inspect_csv(path)
    mapping = map_header(inspection.header, ignore_unknown=settings.ignore_unknown_columns)
    log.info("Landing file OK: %s records, %d columns", fmt_int(inspection.records), len(inspection.header))
    return inspection, mapping


def _landing_files(raw_dir: Path) -> list[Path]:
    """Landing files, oldest first (by modification time, then name)."""
    return sorted(raw_dir.glob("crashes_*.csv"), key=lambda p: (p.stat().st_mtime, p.name))


def latest_landing_file(raw_dir: Path) -> Path | None:
    files = _landing_files(raw_dir)
    return files[-1] if files else None


def sha256_of(path: Path) -> str:
    sha = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(CHUNK_SIZE), b""):
            sha.update(chunk)
    return sha.hexdigest()


# --------------------------------------------------------------------------
# Housekeeping
# --------------------------------------------------------------------------
def _write_manifest(result: ExtractResult) -> None:
    """Small JSON file next to the CSV: where it came from, size, checksum, row count."""
    manifest = result.file_path.with_name(result.file_path.name + ".manifest.json")
    manifest.write_text(json.dumps(result.to_manifest(), indent=2), encoding="utf-8")


def cleanup_old_files(raw_dir: Path, keep: int, current: Path) -> None:
    """Keep only the newest `keep` landing files (0 = keep all). Never deletes `current`."""
    if keep <= 0:
        return
    files = _landing_files(raw_dir)
    for old in files[:-keep]:
        if old == current:
            continue
        for path in (old, old.with_name(old.name + ".manifest.json")):
            if path.exists():
                path.unlink()
                log.info("Retention: removed old landing file %s (RAW_KEEP_FILES=%d)", path.name, keep)


def _remove_quietly(path: Path) -> None:
    try:
        path.unlink(missing_ok=True)
    except OSError:
        pass
