"""PostgreSQL helpers: connection with retries, table checks, run log, load lock.

Connection address
------------------
Inside Docker the pipeline runs in its own container on the `crashes_net`
network, so it reaches the database with the *service name* ``postgres`` on
port 5432 (DB_HOST / DB_PORT are set in docker-compose.yml). ``localhost``
would point to the ingestion container itself.

Driver: psycopg 3. The connection uses autocommit, and every write that must
be all-or-nothing runs inside an explicit ``with conn.transaction():`` block.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, fields
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from .columns import METADATA_COLUMNS, STAGING_SOURCE_COLUMNS
from .config import PROJECT_ROOT, Settings

if TYPE_CHECKING:
    import psycopg

log = logging.getLogger("database")

INGESTION_RUNS_SQL = PROJECT_ROOT / "sql" / "ingestion_runs.sql"

# Any constant number works; every load asks PostgreSQL for this lock so that
# two loads (e.g. a manual run and a scheduled run) can never overlap.
LOAD_LOCK_KEY = 852026001

# Errors where retrying cannot help (wrong password, wrong database name).
_PERMANENT_CONNECT_ERRORS = ("password authentication failed", "does not exist", "no pg_hba.conf entry")


class DatabaseError(Exception):
    """Base class for database problems."""


class DatabaseConnectionError(DatabaseError):
    """PostgreSQL could not be reached or rejected the login."""


class SchemaMismatchError(DatabaseError):
    """staging.crashes_raw is missing or does not have the expected columns."""


# --------------------------------------------------------------------------
# Connection
# --------------------------------------------------------------------------
def connect(settings: Settings) -> "psycopg.Connection":
    """Open a connection, retrying while PostgreSQL is still starting up."""
    import psycopg  # imported here so the other modules can be used without the driver

    attempts = settings.db_connect_retries
    last_msg = ""
    for attempt in range(1, attempts + 1):
        log.info("Connecting to PostgreSQL at %s as user '%s' (attempt %d/%d)",
                 settings.db_target, settings.db_user, attempt, attempts)
        try:
            conn = psycopg.connect(
                host=settings.db_host,
                port=settings.db_port,
                dbname=settings.db_name,
                user=settings.db_user,
                password=settings.db_password,
                connect_timeout=settings.db_connect_timeout,
                application_name="crashes_ingestion",
                autocommit=True,
            )
            version = conn.execute("SHOW server_version").fetchone()[0]
            log.info("Database connection OK: PostgreSQL %s, database '%s'", version, settings.db_name)
            return conn
        except psycopg.OperationalError as exc:
            last_msg = " ".join(str(exc).split())  # one line, no newlines
            if any(text in last_msg for text in _PERMANENT_CONNECT_ERRORS):
                raise DatabaseConnectionError(
                    f"PostgreSQL rejected the connection: {last_msg}. Check POSTGRES_USER / POSTGRES_PASSWORD / "
                    "POSTGRES_DB in .env (the password is fixed when the volume is first created)."
                ) from exc
            if attempt < attempts:
                wait = min(2 ** attempt, 30)
                log.warning("Database not reachable yet (%s) -> retrying in %ds", last_msg, wait)
                time.sleep(wait)
    raise DatabaseConnectionError(f"Could not connect to PostgreSQL at {settings.db_target}: {last_msg}")


def query(conn: psycopg.Connection, sql: str, params: Any = None) -> list[dict[str, Any]]:
    """Run a query and return the rows as dictionaries."""
    with conn.cursor() as cur:
        cur.execute(sql, params)
        if cur.description is None:
            return []
        names = [col.name for col in cur.description]
        return [dict(zip(names, row, strict=True)) for row in cur.fetchall()]


def scalar(conn: psycopg.Connection, sql: str, params: Any = None) -> Any:
    with conn.cursor() as cur:
        cur.execute(sql, params)
        row = cur.fetchone()
        return row[0] if row else None


# --------------------------------------------------------------------------
# Safety checks
# --------------------------------------------------------------------------
def check_staging_table(conn: psycopg.Connection) -> int:
    """Confirm staging.crashes_raw exists with 49 TEXT source columns + metadata.

    Returns the current number of rows in the table.
    """
    rows = query(
        conn,
        """
        SELECT column_name, data_type
        FROM information_schema.columns
        WHERE table_schema = 'staging' AND table_name = 'crashes_raw'
        ORDER BY ordinal_position
        """,
    )
    if not rows:
        raise SchemaMismatchError(
            "Table staging.crashes_raw does not exist. The database volume was created without "
            "sql/schema.sql. Fix: docker compose exec postgres psql -f /sql/schema.sql "
            "(or reset everything with: docker compose down -v, then docker compose up -d)."
        )
    names = [r["column_name"] for r in rows]
    expected = list(STAGING_SOURCE_COLUMNS) + list(METADATA_COLUMNS)
    missing = [c for c in expected if c not in names]
    not_text = [r["column_name"] for r in rows
                if r["column_name"] in STAGING_SOURCE_COLUMNS and r["data_type"] != "text"]
    if missing or not_text:
        raise SchemaMismatchError(
            "staging.crashes_raw does not match the pipeline: "
            f"missing={missing or 'none'}, source columns not TEXT={not_text or 'none'}"
        )
    extra = [c for c in names if c not in expected]
    if extra:
        log.warning("staging.crashes_raw has extra columns the pipeline does not fill: %s", extra)

    current_rows = scalar(conn, "SELECT count(*) FROM staging.crashes_raw")
    log.info("Target table staging.crashes_raw OK: %d source columns (TEXT) + %d metadata columns, %s rows now",
             len(STAGING_SOURCE_COLUMNS), len(METADATA_COLUMNS), f"{current_rows:,}")
    return int(current_rows)


def ensure_run_log(conn: psycopg.Connection) -> None:
    """Create staging.ingestion_runs if it does not exist (same DDL as sql/ingestion_runs.sql).

    Needed for databases created in Phase 1, because PostgreSQL runs the
    init scripts only when the data volume is empty.
    """
    if scalar(conn, "SELECT to_regclass('staging.ingestion_runs') IS NULL"):
        log.info("Creating table staging.ingestion_runs (run log) from sql/ingestion_runs.sql")
        conn.execute(INGESTION_RUNS_SQL.read_text(encoding="utf-8"))


def try_load_lock(conn: psycopg.Connection) -> bool:
    return bool(scalar(conn, "SELECT pg_try_advisory_lock(%s::bigint)", (LOAD_LOCK_KEY,)))


def release_load_lock(conn: psycopg.Connection) -> None:
    scalar(conn, "SELECT pg_advisory_unlock(%s::bigint)", (LOAD_LOCK_KEY,))


# --------------------------------------------------------------------------
# Run log (staging.ingestion_runs)
# --------------------------------------------------------------------------
@dataclass
class RunRecord:
    """One row of staging.ingestion_runs. Field names = column names."""

    run_id: str
    command: str
    status: str = "RUNNING"
    started_at: datetime | None = None
    finished_at: datetime | None = None
    duration_seconds: float | None = None
    source_url: str | None = None
    source_status: str | None = None
    source_row_count: int | None = None
    source_file: str | None = None
    file_bytes: int | None = None
    file_sha256: str | None = None
    records_fetched: int | None = None
    rows_loaded: int | None = None
    rows_replaced: int | None = None
    error_message: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {f.name: getattr(self, f.name) for f in fields(self)}


def close_stale_runs(conn: psycopg.Connection) -> int:
    """Runs still marked RUNNING were interrupted (we hold the lock, so none is active)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE staging.ingestion_runs
            SET status = 'FAILED', finished_at = now(),
                error_message = 'Run did not finish (process was stopped before completion)'
            WHERE status = 'RUNNING'
            """
        )
        return cur.rowcount


def insert_run(conn: psycopg.Connection, record: RunRecord) -> None:
    data = record.as_dict()
    cols = ", ".join(data)
    marks = ", ".join(["%s"] * len(data))
    conn.execute(f"INSERT INTO staging.ingestion_runs ({cols}) VALUES ({marks})", list(data.values()))


def update_run(conn: psycopg.Connection, record: RunRecord) -> None:
    data = record.as_dict()
    run_id = data.pop("run_id")
    assignments = ", ".join(f"{col} = %s" for col in data)
    conn.execute(f"UPDATE staging.ingestion_runs SET {assignments} WHERE run_id = %s", [*data.values(), run_id])


def utc_now() -> datetime:
    return datetime.now(timezone.utc)
