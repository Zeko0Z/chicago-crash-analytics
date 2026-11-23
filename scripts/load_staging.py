"""LOAD: bulk-load a landing CSV into staging.crashes_raw with PostgreSQL COPY.

Loading strategy: FULL REFRESH in ONE transaction
--------------------------------------------------
    BEGIN
      TRUNCATE staging.crashes_raw          -- remove the previous snapshot
      COPY staging.crashes_raw FROM STDIN    -- stream the new snapshot
      check: rows in table == rows we sent == records in the file
    COMMIT                                   -- new snapshot becomes visible

PostgreSQL TRUNCATE is transactional. If anything fails before COMMIT
(network error, bad row, wrong count), the transaction is rolled back and the
previous snapshot is still there, unchanged. Re-running the pipeline replaces
the snapshot instead of appending to it, so it never creates duplicates.

What we do to each value: nothing.
  * every field is copied as text, exactly as it is in the file;
  * an empty CSV field becomes SQL NULL (this is how CSV represents "no value",
    and it is the default of PostgreSQL COPY);
  * no trimming, no type conversion, no de-duplication, no label changes.
The only additions are the metadata columns _source_file (the landing file
name) and _loaded_at (the transaction time, DEFAULT now() in schema.sql).
"""

from __future__ import annotations

import csv
import io
import logging
import time
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .columns import STAGING_SOURCE_COLUMNS, HeaderMapping, map_header
from .logger import fmt_duration, fmt_int

if TYPE_CHECKING:  # psycopg is only needed at run time by the caller
    import psycopg

log = logging.getLogger("load")

TARGET_TABLE = "staging.crashes_raw"
COPY_COLUMNS: tuple[str, ...] = STAGING_SOURCE_COLUMNS + ("_source_file",)
# FORMAT csv: quoted values may contain commas, quotes and line breaks.
# NULL '': an unquoted empty field means "no value" (PostgreSQL's CSV default).
COPY_SQL = f"COPY {TARGET_TABLE} ({', '.join(COPY_COLUMNS)}) FROM STDIN WITH (FORMAT csv, NULL '')"

ROWS_PER_CHUNK = 5_000
PROGRESS_EVERY_ROWS = 200_000


class LoadError(Exception):
    """The load was stopped; the transaction was rolled back."""


@dataclass
class LoadResult:
    source_file: str
    rows_loaded: int
    rows_replaced: int
    loaded_at: str
    duration_seconds: float


class CopyRowStream:
    """Reads the landing CSV record by record and produces COPY-ready CSV text.

    For every record it puts each value in the staging column order (mapping
    by header name) and appends the source file name. Values are not changed.
    Memory stays constant: only ROWS_PER_CHUNK rows are in memory at a time.
    """

    def __init__(self, path: Path, mapping: HeaderMapping, source_file: str,
                 rows_per_chunk: int = ROWS_PER_CHUNK) -> None:
        self.path = path
        self.mapping = mapping
        self.source_file = source_file
        self.rows_per_chunk = rows_per_chunk
        self.rows = 0
        self.blank_lines = 0

    def chunks(self) -> Iterator[str]:
        pairs = self.mapping.pairs()
        width = self.mapping.width
        n_cols = len(STAGING_SOURCE_COLUMNS)
        buffer = io.StringIO()
        writer = csv.writer(buffer, lineterminator="\n")
        pending = 0

        with open(self.path, newline="", encoding="utf-8-sig") as fh:
            reader = csv.reader(fh)
            header = next(reader, None)
            if header is None or tuple(header) != self.mapping.header:
                raise LoadError(f"Header of {self.path.name} changed since it was validated")
            for record in reader:
                if not record:  # blank line, not a record
                    self.blank_lines += 1
                    continue
                if len(record) != width:
                    raise LoadError(f"Record near line {reader.line_num} has {len(record)} fields, expected {width}")
                out = [""] * n_cols
                for src, dst in pairs:
                    out[dst] = record[src]
                out.append(self.source_file)
                writer.writerow(out)
                self.rows += 1
                pending += 1
                if pending >= self.rows_per_chunk:
                    yield buffer.getvalue()
                    buffer.seek(0)
                    buffer.truncate(0)
                    pending = 0
        if pending:
            yield buffer.getvalue()


def _guard_row_drop(previous: int, incoming: int, min_ratio: float, force: bool) -> None:
    """Refuse to replace a big snapshot with a much smaller one (likely a partial export)."""
    if incoming <= 0:
        raise LoadError("Refusing to load: the file has no records (the current snapshot is kept).")
    if previous > 0 and incoming < previous * min_ratio and not force:
        raise LoadError(
            f"Refusing to replace {previous:,} rows with only {incoming:,} rows "
            f"(less than {min_ratio:.0%} of the current snapshot). This usually means a partial export. "
            "The current snapshot is kept. Use --force if the drop is expected."
        )


def load_file(conn: "psycopg.Connection", path: Path, expected_records: int, *,
              min_row_ratio: float = 0.9, force: bool = False,
              ignore_unknown_columns: bool = False) -> LoadResult:
    """Replace the contents of staging.crashes_raw with the records of `path`."""
    from .extract import read_header  # local import keeps module dependencies simple

    mapping = map_header(read_header(path), ignore_unknown=ignore_unknown_columns)
    if mapping.ignored:
        log.warning("Ignoring unknown source columns (IGNORE_UNKNOWN_COLUMNS=true): %s", list(mapping.ignored))
    stream = CopyRowStream(path, mapping, source_file=path.name)

    t0 = time.monotonic()
    log.info("Loading %s into %s (strategy: full refresh in one transaction)", path.name, TARGET_TABLE)
    with conn.transaction():  # COMMIT on success, ROLLBACK on any exception
        with conn.cursor() as cur:
            # Do not wait forever if another session (e.g. an open pgAdmin transaction) holds the table.
            cur.execute("SET LOCAL lock_timeout = '30s'")
            cur.execute("SELECT now()")
            loaded_at = cur.fetchone()[0]
            cur.execute(f"SELECT count(*) FROM {TARGET_TABLE}")
            previous = int(cur.fetchone()[0])
            _guard_row_drop(previous, expected_records, min_row_ratio, force)

            log.info("Current snapshot: %s rows -> will be replaced by %s rows",
                     fmt_int(previous), fmt_int(expected_records))
            cur.execute(f"TRUNCATE TABLE {TARGET_TABLE}")

            next_report = PROGRESS_EVERY_ROWS
            with cur.copy(COPY_SQL) as copy:
                for chunk in stream.chunks():
                    copy.write(chunk)
                    if stream.rows >= next_report:
                        pct = stream.rows / expected_records if expected_records else 0
                        log.info("  copied %s / %s rows (%.0f%%)", fmt_int(stream.rows),
                                 fmt_int(expected_records), pct * 100)
                        next_report += PROGRESS_EVERY_ROWS

            cur.execute(f"SELECT count(*) FROM {TARGET_TABLE}")
            in_table = int(cur.fetchone()[0])
            # Three-way reconciliation. Any difference -> exception -> ROLLBACK.
            if in_table != stream.rows:
                raise LoadError(f"Row count mismatch: sent {stream.rows:,} rows, table has {in_table:,}")
            if in_table != expected_records:
                raise LoadError(f"Row count mismatch: file has {expected_records:,} records, loaded {in_table:,}")
    # The transaction is committed at this point.

    duration = round(time.monotonic() - t0, 1)
    log.info("Load COMMITTED: %s rows in %s (%s replaced). _loaded_at = %s",
             fmt_int(stream.rows), fmt_duration(duration), fmt_int(previous), loaded_at.isoformat())

    # Refresh planner statistics so profiling queries run fast (not critical if it fails).
    try:
        conn.execute(f"ANALYZE {TARGET_TABLE}")
    except Exception as exc:  # noqa: BLE001
        log.warning("ANALYZE %s failed (data is loaded, statistics not refreshed): %s", TARGET_TABLE, exc)
    return LoadResult(
        source_file=path.name,
        rows_loaded=stream.rows,
        rows_replaced=previous,
        loaded_at=loaded_at.isoformat(),
        duration_seconds=duration,
    )
