"""Command-line entry point of the pipeline (Phase 2 ingestion + Phase 3 transform).

Phase 3 commands (service "transform", see scripts/transformation.py):
    docker compose run --rm transform                 # clean -> validate -> load -> quality gate -> views
    docker compose run --rm transform quality         # post-load quality checks only
    docker compose run --rm transform bad-data-test   # Scenario B: planted errors must FAIL and halt

Phase 2 commands (service "ingestion"), inside Docker:
    docker compose run --rm ingestion                 # = run: check -> extract -> load -> profile
    docker compose run --rm ingestion check           # only test source + database connections
    docker compose run --rm ingestion extract         # only download into data/raw
    docker compose run --rm ingestion load            # load the newest file in data/raw (no download)
    docker compose run --rm ingestion load --file data/raw/crashes_20261121T094512Z.csv
    docker compose run --rm ingestion profile         # only profile staging.crashes_raw

Usage (directly on your computer, with Python 3.11+):
    python -m scripts.main run

Exit code: 0 = success, 1 = error, 2 = pre-load validation failed, 3 = quality check failed.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
import traceback
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .config import PROJECT_ROOT, ConfigError, Settings, load_settings
from .logger import banner, fmt_bytes, fmt_duration, fmt_int, setup_logging, summary_block

log = logging.getLogger("pipeline")

PHASE3_COMMANDS = {"transform", "quality", "bad-data-test", "clean", "load-core", "counts"}


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="python -m scripts.main",
        description="Chicago Traffic Crash Analytics - Phase 2 raw ingestion pipeline",
    )
    sub = parser.add_subparsers(dest="command")
    p_run = sub.add_parser("run", help="check + extract + load + profile (default)")
    p_run.add_argument("--skip-profile", action="store_true", help="do not profile after loading")
    p_run.add_argument("--force", action="store_true", help="allow a load much smaller than the current snapshot")
    sub.add_parser("check", help="test the source and database connections only")
    sub.add_parser("extract", help="download the CSV export into data/raw only")
    p_load = sub.add_parser("load", help="load a landing file that is already in data/raw")
    p_load.add_argument("--file", type=Path, help="landing CSV to load (default: newest data/raw/crashes_*.csv)")
    p_load.add_argument("--force", action="store_true", help="allow a load much smaller than the current snapshot")
    p_load.add_argument("--skip-profile", action="store_true", help="do not profile after loading")
    p_prof = sub.add_parser("profile", help="profile staging.crashes_raw and write docs/profiling_report.md")
    p_prof.add_argument("--no-notes-update", action="store_true", help="do not update docs/phase2_notes.md")
    # Phase 3
    sub.add_parser("transform", help="Phase 3: clean raw -> pre-load validation -> load star schema -> quality gate")
    # Phase 4 (Kestra): the same transform, split into two tasks
    sub.add_parser("clean", help="Phase 4: clean raw + pre-load validation only, then write the hand-off file")
    sub.add_parser("load-core", help="Phase 4: load the cleaned run into the star schema + quality gate + views")
    sub.add_parser("counts", help="Phase 4: row counts and duplicate-key checks (sql/idempotency_check.sql)")
    sub.add_parser("quality", help="Phase 3: run the post-load quality checks (sql/quality_checks.sql) now")
    sub.add_parser("bad-data-test", help="Phase 3: Scenario B - planted bad data must be caught (exit 3)")
    args = parser.parse_args(argv)
    if args.command is None:
        args = parser.parse_args(["run", *(argv or [])])
    return args


class Pipeline:
    """Runs the requested steps and keeps the metrics for the log summary."""

    def __init__(self, settings: Settings, args: argparse.Namespace) -> None:
        self.settings = settings
        self.args = args
        self.started = datetime.now(timezone.utc)
        # UTC start time + short random part: sortable, and unique even for two runs in the same second.
        self.run_id = f"{self.started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
        self.t0 = time.monotonic()
        self.conn = None
        self.lock_held = False
        self.run_log_ready = False
        self.run_inserted = False
        self.metrics: dict[str, object] = {
            "source_url": settings.source_csv_url,
            "source_status": "not checked",
            "extraction_status": "not run",
            "db_status": "not connected",
        }
        from .database import RunRecord

        self.record = RunRecord(run_id=self.run_id, command=args.command, started_at=self.started,
                                source_url=settings.source_csv_url)

    # ---------------------------------------------------------------- steps
    def step_database(self, need_lock: bool) -> None:
        from . import database as db

        banner(log, "STEP: DATABASE CONNECTION")
        try:
            self.conn = db.connect(self.settings)
        except db.DatabaseConnectionError:
            self.metrics["db_status"] = "FAILED"
            raise
        self.metrics["db_status"] = f"CONNECTED ({self.settings.db_target})"
        self.metrics["rows_before"] = db.check_staging_table(self.conn)
        db.ensure_run_log(self.conn)
        self.run_log_ready = True
        if need_lock:
            if not db.try_load_lock(self.conn):
                raise RuntimeError("Another load is running right now (PostgreSQL advisory lock is taken). "
                                   "Wait for it to finish and try again.")
            self.lock_held = True
            stale = db.close_stale_runs(self.conn)
            if stale:
                log.warning("Marked %d interrupted earlier run(s) as FAILED in staging.ingestion_runs", stale)
        db.insert_run(self.conn, self.record)
        self.run_inserted = True
        log.info("Run %s registered in staging.ingestion_runs (status RUNNING)", self.run_id)

    def step_source_check(self) -> None:
        from .extract import check_source

        banner(log, "STEP: SOURCE CHECK (Chicago Data Portal)")
        status = check_source(self.settings)
        self.metrics["source_status"] = status.message
        self.metrics["source_row_count"] = status.source_row_count
        self.record.source_status = status.message
        self.record.source_row_count = status.source_row_count

    def step_extract(self):
        from .extract import download_csv

        banner(log, "STEP: EXTRACT (download the CSV export to data/raw)")
        self.metrics["extraction_status"] = "RUNNING"
        try:
            result = download_csv(self.settings, self.run_id)
        except Exception:
            self.metrics["extraction_status"] = "FAILED"
            raise
        self.metrics["extraction_status"] = "SUCCESS"
        self.metrics["records_fetched"] = result.records
        self.metrics["landing_file"] = str(result.file_path.relative_to(PROJECT_ROOT)) \
            if result.file_path.is_relative_to(PROJECT_ROOT) else str(result.file_path)
        self.metrics["file_bytes"] = result.bytes
        self.record.source_file = result.file_name
        self.record.file_bytes = result.bytes
        self.record.file_sha256 = result.sha256
        self.record.records_fetched = result.records
        src = self.metrics.get("source_row_count")
        if isinstance(src, int) and src != result.records:
            log.warning("Source API reported %s rows, the file has %s records (difference %+d). Small differences "
                        "are normal: the dataset is updated during the day and the API count can be cached.",
                        fmt_int(src), fmt_int(result.records), result.records - src)
        return result.file_path, result.records

    def step_existing_file(self) -> tuple[Path, int]:
        from .extract import latest_landing_file, sha256_of, validate_existing_file

        banner(log, "STEP: SELECT LANDING FILE (no download)")
        path = self.args.file
        if path is None:
            path = latest_landing_file(self.settings.raw_data_dir)
            if path is None:
                raise FileNotFoundError(f"No crashes_*.csv file in {self.settings.raw_data_dir}. Run `extract` first.")
        elif not path.is_absolute():
            path = (PROJECT_ROOT / path) if not path.exists() else path.resolve()
        inspection, _ = validate_existing_file(path, self.settings)
        self.metrics["extraction_status"] = "SKIPPED (existing landing file)"
        self.metrics["records_fetched"] = inspection.records
        self.metrics["landing_file"] = path.name
        self.metrics["file_bytes"] = path.stat().st_size
        self.record.source_file = path.name
        self.record.file_bytes = path.stat().st_size
        self.record.file_sha256 = sha256_of(path)
        self.record.records_fetched = inspection.records
        return path, inspection.records

    def step_load(self, path: Path, records: int) -> None:
        from .load_staging import load_file

        banner(log, "STEP: LOAD (COPY into staging.crashes_raw)")
        result = load_file(self.conn, path, records, min_row_ratio=self.settings.load_min_row_ratio,
                           force=getattr(self.args, "force", False),
                           ignore_unknown_columns=self.settings.ignore_unknown_columns)
        self.metrics["rows_loaded"] = result.rows_loaded
        self.metrics["rows_replaced"] = result.rows_replaced
        self.record.rows_loaded = result.rows_loaded
        self.record.rows_replaced = result.rows_replaced

    def step_profile(self) -> None:
        from . import database as db
        from .profiling import run_profile, write_outputs

        banner(log, "STEP: PROFILE (read-only checks on staging.crashes_raw)")
        profile = run_profile(lambda sql: db.query(self.conn, sql))
        notes = None if getattr(self.args, "no_notes_update", False) \
            else self.settings.profile_output_dir / "phase2_notes.md"
        written = write_outputs(profile, self.settings.profile_output_dir, notes)
        for path in written:
            log.info("Profiling output written: %s", path)
        self.metrics["profiling"] = f"DONE ({len(profile.get('rules', []))} rules checked)"

    # ---------------------------------------------------------------- driver
    def execute(self) -> int:
        cmd = self.args.command
        banner(log, f"CHICAGO CRASHES INGESTION v{__version__} | command={cmd} | run_id={self.run_id}")
        log.info("Pipeline start (UTC): %s", self.started.isoformat(timespec="seconds"))
        log.info("Source URL: %s", self.settings.source_csv_url)
        log.info("Database  : %s (user %s)", self.settings.db_target, self.settings.db_user)
        error: BaseException | None = None
        try:
            if cmd == "check":
                self.step_source_check()
                self._probe_header()
                self.step_database(need_lock=False)
            elif cmd == "extract":
                self.step_source_check()
                self.step_extract()
            elif cmd == "run":
                self.step_database(need_lock=True)  # fail fast: no download if the DB is down
                self.step_source_check()
                path, records = self.step_extract()
                self.step_load(path, records)
                if not self.args.skip_profile:
                    self.step_profile()
            elif cmd == "load":
                self.step_database(need_lock=True)
                path, records = self.step_existing_file()
                self.step_load(path, records)
                if not self.args.skip_profile:
                    self.step_profile()
            elif cmd == "profile":
                self.step_database(need_lock=False)
                self.step_profile()
        except KeyboardInterrupt as exc:
            error = exc
            log.error("Interrupted by the user")
        except Exception as exc:  # every failure ends here, is logged, and gives exit code 1
            error = exc
            log.error("FAILED: %s: %s", type(exc).__name__, exc)
            log.debug("Traceback:\n%s", traceback.format_exc())
            if "rows_loaded" in self.metrics:
                log.error("Note: the load itself was COMMITTED; only a later step failed.")
            else:
                log.error("Nothing was changed in staging.crashes_raw (the previous snapshot is intact).")
        finally:
            self._finish(error)
        if isinstance(error, KeyboardInterrupt):
            return 130
        return 0 if error is None else 1

    def _probe_header(self) -> None:
        from .columns import map_header
        from .extract import probe_csv_header

        log.info("Opening the CSV export to read only its header ...")
        header = probe_csv_header(self.settings)
        map_header(header, ignore_unknown=self.settings.ignore_unknown_columns)
        self.metrics["extraction_status"] = f"CSV export reachable, header OK ({len(header)} columns)"
        log.info("CSV export reachable; header has %d columns and matches staging.crashes_raw", len(header))

    def _finish(self, error: BaseException | None) -> None:
        finished = datetime.now(timezone.utc)
        duration = round(time.monotonic() - self.t0, 1)
        status = "SUCCESS" if error is None else "FAILED"
        self.record.status = status
        self.record.finished_at = finished
        self.record.duration_seconds = duration
        if error is not None:
            self.record.error_message = f"{type(error).__name__}: {error}"[:2000]

        if self.conn is not None:
            from . import database as db

            try:
                if self.run_inserted:
                    db.update_run(self.conn, self.record)
                elif self.run_log_ready:  # failed before registration (e.g. lock busy): log it anyway
                    db.insert_run(self.conn, self.record)
                if self.lock_held:
                    db.release_load_lock(self.conn)
            except Exception as exc:  # the database may be the thing that failed
                log.warning("Could not write the run result to staging.ingestion_runs: %s", exc)
            finally:
                self.conn.close()

        m = self.metrics
        rows = [
            ("Run ID", self.run_id),
            ("Command", self.record.command),
            ("Status", status),
            ("Started (UTC)", self.started.isoformat(timespec="seconds")),
            ("Finished (UTC)", finished.isoformat(timespec="seconds")),
            ("Duration", fmt_duration(duration)),
            ("Source URL", m["source_url"]),
            ("Source connection", m["source_status"]),
            ("Source row count (API)", fmt_int(m.get("source_row_count"))),  # type: ignore[arg-type]
            ("Extraction status", m["extraction_status"]),
            ("Landing file", m.get("landing_file", "n/a")),
            ("File size", fmt_bytes(m.get("file_bytes"))),  # type: ignore[arg-type]
            ("Records fetched", fmt_int(m.get("records_fetched"))),  # type: ignore[arg-type]
            ("Database", m["db_status"]),
            ("Rows replaced", fmt_int(m.get("rows_replaced"))),  # type: ignore[arg-type]
            ("Rows loaded", fmt_int(m.get("rows_loaded"))),  # type: ignore[arg-type]
            ("Profiling", m.get("profiling", "not run")),
        ]
        if error is not None:
            rows.append(("Error", self.record.error_message))
        summary_block(log, "PIPELINE SUMMARY", rows)
        self._append_jsonl(rows)

    def _append_jsonl(self, rows: list[tuple[str, object]]) -> None:
        """One JSON line per run in logs/runs.jsonl - works even when the database is down."""
        try:
            self.settings.log_dir.mkdir(parents=True, exist_ok=True)
            data = {k.lower().replace(" ", "_").replace("(", "").replace(")", ""): v for k, v in rows}
            with open(self.settings.log_dir / "runs.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps(data, default=str) + "\n")
        except OSError as exc:
            log.warning("Could not write logs/runs.jsonl: %s", exc)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        settings = load_settings()
    except ConfigError as exc:
        setup_logging("INFO", None)
        log.error("Configuration error: %s", exc)
        return 1
    log_file = setup_logging(settings.log_level, settings.log_dir)
    if log_file:
        log.debug("Logging to %s", log_file)
    if args.command in PHASE3_COMMANDS:
        from .transformation import TransformPipeline

        return TransformPipeline(settings, args).execute()
    return Pipeline(settings, args).execute()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
