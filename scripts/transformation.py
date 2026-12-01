"""TRANSFORM (Phase 3 orchestrator): raw -> clean -> validated -> star schema -> quality gate -> views.

    docker compose run --rm transform                 # the full Phase 3 pipeline (command "transform")
    docker compose run --rm transform quality         # post-load checks on the current data only
    docker compose run --rm transform bad-data-test   # Scenario B: planted bad data must be caught

Steps of `transform` (any failure stops everything after it):
  1. read   staging.crashes_raw (read-only, ordered by id, 5,000 rows per round trip)
  2. clean  cleaning.py rules -> data/clean/crashes_clean_<run>.csv + crashes_rejected_<run>.csv
  3. GATE 1 validation.py pre-load checks on the files        -> fail = exit 2, database untouched
  4. load   load_core.py + sql/transformations.sql (one transaction)
  5. GATE 2 sql/quality_checks.sql before COMMIT               -> fail = ROLLBACK, exit 3
  6. views  downstream: the analytical views are queried and summarised (only after a PASS)

Every run is recorded in staging.cleaning_runs (status, counts, failed step, error).

Phase 4 (Kestra) runs the same steps as two separate tasks, so the orchestrator shows
"Cleaning" and "PostgreSQL Loading" as two boxes in its topology:

    python -m scripts.main clean       # steps 1-3, then writes data/clean/handoff_latest.json
    python -m scripts.main load-core   # steps 4-6 for the run named in the hand-off file

Both reuse the functions below (no second implementation). The hand-off file records the
clean/rejected files, their SHA-256 checksums, the cleaning counts and a fingerprint of
staging.crashes_raw; load-core refuses to load if any of them changed in between.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import os
import logging
import re
import time
import traceback
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from . import __version__
from . import database as db
from .cleaning import CLEAN_COLUMNS, FIX_RULES, REJECT_RULES, Cleaner, CleaningStats, Rejection, \
    group_by_id, split_duplicates, to_csv_value
from .columns import STAGING_SOURCE_COLUMNS
from .config import PROJECT_ROOT, Settings
from .logger import banner, fmt_duration, fmt_int, summary_block
from .quality_checks import QualityCheckError, QualityReport, enforce, log_summary, run_checks, save_results, \
    write_report
from .validation import REJECTED_COLUMNS, PreLoadValidationError, validate_clean_file

log = logging.getLogger("transform")

PHASE3_SCHEMA_SQL = PROJECT_ROOT / "sql" / "phase3_schema.sql"
IDEMPOTENCY_SQL = PROJECT_ROOT / "sql" / "idempotency_check.sql"   # Phase 4
FETCH_SIZE = 5_000
EXIT_OK, EXIT_ERROR, EXIT_VALIDATION, EXIT_QUALITY = 0, 1, 2, 3
VIEWS = ("analytics.v_crashes_enriched", "analytics.v_q1_injury_rate_by_day_hour",
         "analytics.v_q2_cause_severity", "analytics.v_q3_weather_lighting_risk", "analytics.v_monthly_trend")
HANDOFF_FILE = "handoff_latest.json"   # Phase 4: written by `clean`, read by `load-core`


class HandoffError(RuntimeError):
    """The clean -> load-core hand-off is missing, stale or does not match the files / raw table."""


@dataclass
class CleanOutput:
    clean_path: Path
    rejected_path: Path
    stats: CleaningStats
    raw_source_file: str | None
    raw_loaded_at: datetime | None


# ---------------------------------------------------------------------------
# Step 1 + 2: read raw (read-only) and clean
# ---------------------------------------------------------------------------
def read_and_clean(conn: Any, settings: Settings, run_id: str, now: datetime) -> CleanOutput:
    out_dir = settings.clean_data_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    clean_path = out_dir / f"crashes_clean_{run_id}.csv"
    rejected_path = out_dir / f"crashes_rejected_{run_id}.csv"
    stats = CleaningStats()
    cleaner = Cleaner(stats, now)
    cols = list(STAGING_SOURCE_COLUMNS) + ["_source_file"]
    # COLLATE "C" = byte order, the same order Python uses -> the clean file is sorted by id,
    # which lets validation prove uniqueness and lets duplicates arrive next to each other.
    sql = (f"SELECT {', '.join(cols)} FROM staging.crashes_raw "
           f"ORDER BY btrim(crash_record_id) COLLATE \"C\" NULLS LAST, "
           f"md5(ROW({', '.join(STAGING_SOURCE_COLUMNS)})::text)")

    info = db.query(conn, "SELECT max(_source_file) AS f, max(_loaded_at) AS t, count(*) AS n "
                          "FROM staging.crashes_raw")[0]
    log.info("Raw snapshot: %s rows from %s (loaded %s) - read-only", fmt_int(info["n"]), info["f"], info["t"])
    if not info["n"]:
        raise db.DatabaseError("staging.crashes_raw is empty - run the Phase 2 ingestion first: "
                               "docker compose run --rm ingestion")
    t0 = time.monotonic()

    with open(clean_path, "w", newline="", encoding="utf-8") as cf, \
            open(rejected_path, "w", newline="", encoding="utf-8") as rf:
        clean_writer = csv.writer(cf, lineterminator="\n")
        rejected_writer = csv.writer(rf, lineterminator="\n")
        clean_writer.writerow(CLEAN_COLUMNS)
        rejected_writer.writerow(REJECTED_COLUMNS)

        def reject(number: int, raw: dict, rejection: Rejection) -> None:
            stats.rejected[rejection.rule_id] += 1
            crash_id = " ".join((raw.get("crash_record_id") or "").split()) or ""
            rejected_writer.writerow([run_id, number, crash_id, rejection.rule_id, rejection.reason,
                                      json.dumps(raw, ensure_ascii=False)])

        with conn.transaction():  # a server-side cursor lives inside a transaction (read-only here)
            conn.execute("SET LOCAL work_mem = '256MB'")
            with conn.cursor(name="raw_reader") as cur:
                cur.itersize = FETCH_SIZE
                cur.execute(sql)
                numbered = ((i, dict(zip(cols, row, strict=True))) for i, row in enumerate(cur, start=1))
                for group in group_by_id(numbered):
                    stats.raw_rows += len(group)
                    (number, raw), duplicates = split_duplicates(group)
                    for dup_number, dup_raw, rejection in duplicates:
                        reject(dup_number, dup_raw, rejection)
                    result = cleaner.clean(raw)
                    if isinstance(result, Rejection):
                        reject(number, raw, result)
                        continue
                    stats.clean_rows += 1
                    for col in STAGING_SOURCE_COLUMNS:
                        if raw.get(col) is not None and raw[col].strip() != "":
                            stats.raw_filled[col] += 1
                    for col in CLEAN_COLUMNS:
                        if result.get(col) is not None:
                            stats.clean_filled[col] += 1
                    clean_writer.writerow([to_csv_value(result.get(col)) for col in CLEAN_COLUMNS])
                    if stats.raw_rows % 200_000 < len(group):
                        log.info("  cleaned %s rows ...", fmt_int(stats.raw_rows))

    log.info("Cleaning done in %s: raw %s -> clean %s, rejected %s (of which duplicates %s)",
             fmt_duration(time.monotonic() - t0), fmt_int(stats.raw_rows), fmt_int(stats.clean_rows),
             fmt_int(stats.rejected_rows), fmt_int(stats.duplicate_rows_removed))
    for rule, n in sorted(stats.rejected.items()):
        log.info("  rejected  %-28s %s row(s)", rule, fmt_int(n))
    for rule, n in sorted(stats.fixes.items()):
        log.info("  fixed     %-28s %s value(s)", rule, fmt_int(n))
    return CleanOutput(clean_path, rejected_path, stats, info["f"], info["t"])


# ---------------------------------------------------------------------------
# Reports written to docs/ (bind-mounted, committed to Git after a real run)
# ---------------------------------------------------------------------------
def update_marked_block(path: Path, name: str, content: str) -> bool:
    """Replace the text between <!-- NAME:START --> and <!-- NAME:END --> in a Markdown file."""
    if not path.is_file():
        return False
    start, end = f"<!-- {name}:START -->", f"<!-- {name}:END -->"
    text = path.read_text(encoding="utf-8")
    pattern = re.compile(re.escape(start) + r".*?" + re.escape(end), re.DOTALL)
    if not pattern.search(text):
        return False
    path.write_text(pattern.sub(lambda _m: f"{start}\n{content}\n{end}", text), encoding="utf-8")
    return True


# Columns shown in the before/after table of the cleaning report (raw column -> clean column)
BEFORE_AFTER = (
    ("crash_record_id", "crash_record_id"), ("crash_date", "crash_date"),
    ("crash_hour", "crash_hour"), ("weather_condition", "weather_condition"),
    ("lighting_condition", "lighting_condition"), ("prim_contributory_cause", "prim_contributory_cause"),
    ("damage", "damage"), ("injuries_total", "injuries_total"), ("posted_speed_limit", "posted_speed_limit"),
    ("lane_cnt", "lane_cnt"), ("num_units", "num_units"), ("hit_and_run_i", "hit_and_run_i"),
    ("date_police_notified", "date_police_notified"), ("street_direction", "street_direction"),
    ("latitude", "latitude"), ("longitude", "longitude"),
)


def write_cleaning_report(out: CleanOutput, run_id: str, docs_dir: Path, *, failed: bool = False) -> list[Path]:
    """cleaning_report.md/.json after a successful run; cleaning_report_failed.* when the run failed later."""
    s = out.stats
    data = {"run_id": run_id, "generated_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "raw_source_file": out.raw_source_file, "raw_loaded_at": str(out.raw_loaded_at), **s.as_dict()}
    lines = [
        "# Cleaning Report - raw -> clean (Phase 3)" + (" - FAILED RUN, nothing was loaded" if failed else ""),
        "",
        "> Generated automatically by `scripts/transformation.py` from the rows really read from "
        "`staging.crashes_raw`. Rules: [DATA_QUALITY.md](../DATA_QUALITY.md).",
        "",
        f"- **Run id:** `{run_id}`  **Raw snapshot:** `{out.raw_source_file}` (loaded {out.raw_loaded_at})",
        "",
        "## Row counts (before / after)",
        "",
        "| Step | Rows |",
        "|---|---:|",
        f"| Raw rows read from `staging.crashes_raw` | {s.raw_rows:,} |",
    ]
    for rule, n in sorted(s.rejected.items()):
        lines.append(f"| − rejected by `{rule}` ({REJECT_RULES[rule]}) | {n:,} |")
    lines += [f"| **Clean rows (loaded into `core.crashes`)** | **{s.clean_rows:,}** |",
              f"| Check: raw − rejected − clean | {s.raw_rows - s.rejected_rows - s.clean_rows:,} |", "",
              "## Values fixed inside kept rows (the row stays, the bad value is fixed or set to NULL)", "",
              "| Rule | What it does | Values changed | Columns |", "|---|---|---:|---|"]
    for rule, n in sorted(s.fixes.items()):
        columns = ", ".join(f"{c} ({k:,})" for (r, c), k in sorted(s.fixes_by_column.items()) if r == rule)
        lines.append(f"| `{rule}` | {FIX_RULES[rule]} | {n:,} | {columns} |")
    if not s.fixes:
        lines.append("| – | no value needed fixing | 0 | |")
    lines += ["", "## Filled values per column (kept rows): raw before vs clean after", "",
              "| Column | Raw: non-empty | Clean: non-NULL | Set to NULL by cleaning | Added by cleaning |",
              "|---|---:|---:|---:|---:|"]
    for raw_col, clean_col in BEFORE_AFTER:
        before, after = s.raw_filled[raw_col], s.clean_filled[clean_col]
        lines.append(f"| `{clean_col}` | {before:,} | {after:,} | {max(before - after, 0):,} "
                     f"| {max(after - before, 0):,} |")
    lines.append("")
    docs_dir.mkdir(parents=True, exist_ok=True)
    stem = "cleaning_report_failed" if failed else "cleaning_report"
    md, js = docs_dir / f"{stem}.md", docs_dir / f"{stem}.json"
    md.write_text("\n".join(lines), encoding="utf-8")
    js.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")
    return [md, js]


def cleaning_summary_block(out: CleanOutput, run_id: str) -> str:
    s = out.stats
    rejected = ", ".join(f"{r} {n:,}" for r, n in sorted(s.rejected.items())) or "none"
    fixes = ", ".join(f"{r} {n:,}" for r, n in sorted(s.fixes.items(), key=lambda kv: -kv[1])) or "none"
    return "\n".join([
        f"_Verified on the loaded data by run `{run_id}` (raw snapshot `{out.raw_source_file}`). "
        "Full report: [`cleaning_report.md`](cleaning_report.md)._",
        "",
        "| Raw rows | Clean rows loaded | Rejected rows | of which duplicates |",
        "|---:|---:|---:|---:|",
        f"| {s.raw_rows:,} | {s.clean_rows:,} | {s.rejected_rows:,} | {s.duplicate_rows_removed:,} |",
        "",
        f"- Rejected by rule: {rejected}.",
        f"- Values fixed by rule: {fixes}.",
    ])


def write_analytics_report(conn: Any, docs_dir: Path, run_id: str) -> tuple[Path, dict[str, int]]:
    """Downstream step: query every analytical view and save the top answers."""
    counts = {v: int(db.scalar(conn, f"SELECT count(*) FROM {v}")) for v in VIEWS}
    for view, n in counts.items():
        log.info("  %-45s %s rows", view, fmt_int(n))
    q1 = db.query(conn, "SELECT day_name, crash_hour, crash_count, injury_crash_pct FROM "
                        "analytics.v_q1_injury_rate_by_day_hour "
                        "ORDER BY injury_rate_rank, day_name, crash_hour LIMIT 5")
    q2 = db.query(conn, "SELECT prim_contributory_cause, crash_count, severe_crashes_per_1000 FROM "
                        "analytics.v_q2_cause_severity ORDER BY severity_rank, prim_contributory_cause LIMIT 5")
    q3 = db.query(conn, "SELECT weather_condition, lighting_condition, crash_count, injury_crash_pct, "
                        "relative_injury_risk FROM analytics.v_q3_weather_lighting_risk "
                        "ORDER BY relative_injury_risk DESC, crash_count DESC LIMIT 5")

    def table(rows: list[dict]) -> list[str]:
        if not rows:
            return ["_No rows (not enough data in the 2018-2025 window)._"]
        keys = list(rows[0])
        out = ["| " + " | ".join(keys) + " |", "|" + "---|" * len(keys)]
        out += ["| " + " | ".join(str(r[k]) for k in keys) + " |" for r in rows]
        return out

    lines = ["# Analytical Views - results after the last successful load", "",
             f"> Generated automatically by `scripts/transformation.py` (run `{run_id}`) after all mandatory "
             "quality checks passed. SQL: [`sql/views.sql`](../sql/views.sql), "
             "[`sql/analytical_queries.sql`](../sql/analytical_queries.sql).", "",
             "| View | Rows |", "|---|---:|"] + [f"| `{v}` | {n:,} |" for v, n in counts.items()]
    lines += ["", "## Q1 - most dangerous day x hour (top 5 by injury-crash %)", "", *table(q1),
              "", "## Q2 - most dangerous primary causes (top 5 by severe crashes per 1,000)", "", *table(q2),
              "", "## Q3 - riskiest weather x lighting combinations (relative risk, 1.00 = average)", "",
              *table(q3), ""]
    path = docs_dir / "analytics_report.md"
    path.write_text("\n".join(lines), encoding="utf-8")
    return path, counts


def cleanup_old(dir_: Path, pattern: str, keep: int) -> None:
    if keep <= 0:
        return
    files = sorted(dir_.glob(pattern), key=lambda p: (p.stat().st_mtime, p.name))
    for old in files[:-keep]:
        old.unlink(missing_ok=True)
        log.info("Retention: removed %s (CLEAN_KEEP_FILES=%d)", old.name, keep)


# ---------------------------------------------------------------------------
# Phase 4: hand-off between the `clean` and `load-core` tasks of the Kestra flow
# ---------------------------------------------------------------------------
def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        while chunk := fh.read(1 << 20):
            digest.update(chunk)
    return digest.hexdigest()


def raw_fingerprint(conn: Any) -> dict[str, Any]:
    """Identity of the raw snapshot: a new ingestion changes at least _loaded_at."""
    row = db.query(conn, "SELECT count(*) AS n, max(_source_file) AS f, max(_loaded_at) AS t "
                         "FROM staging.crashes_raw")[0]
    return {"rows": int(row["n"]), "source_file": row["f"], "loaded_at": None if row["t"] is None else str(row["t"])}


def stats_to_dict(s: CleaningStats) -> dict[str, Any]:
    return {"raw_rows": s.raw_rows, "clean_rows": s.clean_rows, "rejected": dict(s.rejected),
            "fixes": dict(s.fixes), "fixes_by_column": [[r, c, n] for (r, c), n in s.fixes_by_column.items()],
            "raw_filled": dict(s.raw_filled), "clean_filled": dict(s.clean_filled)}


def stats_from_dict(d: dict[str, Any]) -> CleaningStats:
    s = CleaningStats(raw_rows=int(d["raw_rows"]), clean_rows=int(d["clean_rows"]))
    s.rejected.update(d["rejected"])
    s.fixes.update(d["fixes"])
    s.fixes_by_column.update({(r, c): n for r, c, n in d["fixes_by_column"]})
    s.raw_filled.update(d["raw_filled"])
    s.clean_filled.update(d["clean_filled"])
    return s


def write_handoff(out: CleanOutput, run_id: str, fingerprint: dict[str, Any], validation: str,
                  clean_seconds: float) -> Path:
    """Atomic write (temp file + rename): load-core never sees a half-written hand-off."""
    path = out.clean_path.parent / HANDOFF_FILE
    data = {
        "run_id": run_id,
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "clean_file": out.clean_path.name, "clean_sha256": file_sha256(out.clean_path),
        "rejected_file": out.rejected_path.name, "rejected_sha256": file_sha256(out.rejected_path),
        "raw_source_file": out.raw_source_file,
        "raw_loaded_at": None if out.raw_loaded_at is None else str(out.raw_loaded_at),
        "raw_fingerprint": fingerprint, "pre_load_validation": validation,
        "clean_seconds": round(clean_seconds, 1), "stats": stats_to_dict(out.stats),
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2), encoding="utf-8")
    os.replace(tmp, path)
    return path


def read_handoff(clean_dir: Path) -> dict[str, Any]:
    path = clean_dir / HANDOFF_FILE
    if not path.exists():
        raise HandoffError(f"{path} not found - run the cleaning step first: python -m scripts.main clean")
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise HandoffError(f"{path} cannot be read ({exc}) - run the cleaning step again") from exc


# ---------------------------------------------------------------------------
# Orchestrator
# ---------------------------------------------------------------------------
class TransformPipeline:
    def __init__(self, settings: Settings, args: argparse.Namespace) -> None:
        self.settings = settings
        self.args = args
        self.command = args.command
        self.started = datetime.now(timezone.utc)
        self.run_id = f"{self.started.strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}"
        self.t0 = time.monotonic()
        self.conn: Any = None
        self.lock_held = False
        self.run_registered = False
        self.failed_step: str | None = None
        self.metrics: dict[str, Any] = {"pre_load_validation": "not run", "quality": "not run",
                                        "analytics": "not run"}
        self.clean: CleanOutput | None = None
        self.prior_seconds = 0.0  # load-core: time already spent by the clean task of the same run

    # ---- common ------------------------------------------------------------
    def _connect(self, need_lock: bool, keep_run_id: str | None = None) -> None:
        banner(log, "STEP: DATABASE CONNECTION")
        self.conn = db.connect(self.settings)
        db.check_staging_table(self.conn)
        if need_lock:  # same lock as the Phase 2 ingestion: raw cannot change while we transform
            if not db.try_load_lock(self.conn):
                raise RuntimeError("Another load (ingestion or transform) is running - advisory lock is taken.")
            self.lock_held = True
        missing = db.scalar(self.conn, "SELECT to_regclass('staging.cleaning_runs') IS NULL")
        if missing or need_lock:  # idempotent; applied for databases created in Phase 1/2
            log.info("Applying sql/phase3_schema.sql (Phase 3 constraints + audit tables, idempotent)")
            self.conn.execute(PHASE3_SCHEMA_SQL.read_text(encoding="utf-8"))
        if need_lock:
            # keep_run_id: the run that load-core is about to finish (cleaned, waiting for its load).
            stale = self.conn.execute(
                "UPDATE staging.cleaning_runs SET status = 'FAILED', finished_at = now(), "
                "error_message = 'Run did not finish (process stopped, or cleaned but never loaded)' "
                "WHERE status = 'RUNNING' AND run_id IS DISTINCT FROM %s", (keep_run_id,)).rowcount
            if stale and stale > 0:
                log.warning("Marked %d interrupted earlier transform run(s) as FAILED", stale)

    def _register_run(self) -> None:
        self.conn.execute("INSERT INTO staging.cleaning_runs (run_id, status, started_at) VALUES (%s, 'RUNNING', %s)",
                          (self.run_id, self.started))
        self.run_registered = True

    # ---- commands ----------------------------------------------------------
    def transform(self) -> None:
        """Phase 3 in one process: steps 1-6 under one advisory lock."""
        self._connect(need_lock=True)
        self._register_run()
        out = self._clean_and_validate()
        self._load_and_report(out)

    def clean_step(self) -> None:
        """Phase 4 task "Cleaning": steps 1-3, then the hand-off file for `load-core`."""
        self._connect(need_lock=True)
        self._register_run()
        t0 = time.monotonic()
        out = self._clean_and_validate()
        path = write_handoff(out, self.run_id, raw_fingerprint(self.conn), self.metrics["pre_load_validation"],
                             time.monotonic() - t0)
        self.metrics["handoff"] = str(path)
        log.info("Hand-off written: %s (run %s waits for: python -m scripts.main load-core)", path, self.run_id)
        self.failed_step = None

    def load_core(self) -> None:
        """Phase 4 task "PostgreSQL Loading": steps 4-6 for the run that `clean` prepared."""
        banner(log, "STEP: READ HAND-OFF FROM THE CLEANING TASK")
        handoff = read_handoff(self.settings.clean_data_dir)
        self._connect(need_lock=True, keep_run_id=handoff["run_id"])
        self.failed_step = "load"
        self._resume_run(handoff)
        self._load_and_report(self.clean)

    def _resume_run(self, h: dict[str, Any]) -> None:
        """Check that nothing changed between the two tasks, then continue the same run_id."""
        run_id = h["run_id"]
        row = db.query(self.conn, "SELECT status FROM staging.cleaning_runs WHERE run_id = %s", (run_id,))
        if not row:
            raise HandoffError(f"Run {run_id} from the hand-off is not in staging.cleaning_runs - run `clean` again")
        if row[0]["status"] == "SUCCESS":
            raise HandoffError(f"Run {run_id} is already loaded (status SUCCESS). Nothing to do: run `clean` "
                               "first to prepare a new load (the Kestra flow always does both).")
        # From here on a failure marks this run FAILED (failed_step "load"), with the reason.
        self.run_id = run_id
        self.run_registered = True
        clean_dir = self.settings.clean_data_dir
        clean_path, rejected_path = clean_dir / h["clean_file"], clean_dir / h["rejected_file"]
        for path, key in ((clean_path, "clean_sha256"), (rejected_path, "rejected_sha256")):
            if not path.exists():
                raise HandoffError(f"{path} is missing - run `clean` again")
            if file_sha256(path) != h[key]:
                raise HandoffError(f"{path.name} changed after cleaning (SHA-256 differs) - run `clean` again")
        now = raw_fingerprint(self.conn)
        if now != h["raw_fingerprint"]:
            raise HandoffError(f"staging.crashes_raw changed after cleaning (was {h['raw_fingerprint']}, "
                               f"now {now}) - run `clean` again so the load matches the raw snapshot")
        self.prior_seconds = float(h.get("clean_seconds") or 0)
        self.conn.execute("UPDATE staging.cleaning_runs SET status = 'RUNNING', failed_step = NULL, "
                          "finished_at = NULL, error_message = NULL WHERE run_id = %s", (run_id,))
        self.clean = CleanOutput(clean_path, rejected_path, stats_from_dict(h["stats"]),
                                 h.get("raw_source_file"), h.get("raw_loaded_at"))
        self.metrics["pre_load_validation"] = h.get("pre_load_validation", "PASS")
        log.info("Continuing run %s: %s verified (SHA-256), raw snapshot unchanged (%s rows)",
                 run_id, h["clean_file"], fmt_int(now["rows"]))

    def _clean_and_validate(self) -> CleanOutput:
        banner(log, "STEP 1-2: READ RAW (read-only) + CLEAN (Python rules)")
        self.failed_step = "cleaning"
        now = datetime.now(timezone.utc).replace(tzinfo=None)
        self.clean = out = read_and_clean(self.conn, self.settings, self.run_id, now)
        s = out.stats
        self.conn.execute(
            "UPDATE staging.cleaning_runs SET raw_source_file = %s, raw_loaded_at = %s, raw_rows = %s, "
            "clean_rows = %s, rejected_rows = %s, duplicate_rows_removed = %s, rule_counts = %s::jsonb "
            "WHERE run_id = %s",
            (out.raw_source_file, out.raw_loaded_at, s.raw_rows, s.clean_rows, s.rejected_rows,
             s.duplicate_rows_removed, json.dumps({"rejected": dict(s.rejected), "fixed": dict(s.fixes)}),
             self.run_id))

        banner(log, "STEP 3: PRE-LOAD VALIDATION (gate 1 - before any database insert)")
        self.failed_step = "pre_load_validation"
        try:
            validate_clean_file(out.clean_path, out.rejected_path, raw_rows=s.raw_rows, expected_clean=s.clean_rows,
                                expected_rejected=s.rejected_rows, max_reject_ratio=self.settings.max_reject_ratio)
        except PreLoadValidationError:
            self.metrics["pre_load_validation"] = "FAIL"
            raise
        self.metrics["pre_load_validation"] = "PASS (10/10 checks)"
        return out

    def _load_and_report(self, out: CleanOutput) -> None:
        s = out.stats
        docs = self.settings.profile_output_dir
        banner(log, "STEP 4-5: LOAD STAR SCHEMA + POST-LOAD QUALITY GATE (one transaction)")
        self.failed_step = "quality_checks"
        from .load_core import load_clean_data

        def mark_success(conn: Any, report: QualityReport) -> None:  # runs inside the transaction
            save_results(conn, self.run_id, report)
            conn.execute("UPDATE staging.cleaning_runs SET status = 'SUCCESS', failed_step = NULL, "
                         "quality_failed = 0, quality_warnings = %s WHERE run_id = %s",
                         (len(report.warnings), self.run_id))

        try:
            result = load_clean_data(self.conn, clean_path=out.clean_path, rejected_path=out.rejected_path,
                                     run_id=self.run_id, expected_rows=s.clean_rows, before_commit=mark_success)
        except QualityCheckError as exc:
            self._record_quality(exc.report, "Quality Report - last transform run (FAILED, rolled back)")
            raise
        self.metrics.update(rows_loaded=result.rows_loaded, rows_replaced=result.rows_replaced,
                            quality=self._quality_text(result.quality), dimensions=result.dimension_rows)
        write_report(result.quality, docs / "quality_report.md", self.run_id,
                     "Quality Report - last transform run (Scenario A: clean data)")
        for path in write_cleaning_report(out, self.run_id, docs):
            log.info("Cleaning report written: %s", path)
        update_marked_block(docs / "phase3_notes.md", "CLEANING-SUMMARY", cleaning_summary_block(out, self.run_id))
        update_marked_block(docs / "phase3_notes.md", "QUALITY-SUMMARY", self._quality_block(result.quality))

        banner(log, "STEP 6: ANALYTICAL VIEWS (downstream - only reached after a PASS)")
        self.failed_step = "analytics"
        path, counts = write_analytics_report(self.conn, docs, self.run_id)
        self.metrics["analytics"] = f"OK ({len(counts)} views queried, report {path.name})"
        self.failed_step = None
        cleanup_old(self.settings.clean_data_dir, "crashes_clean_*.csv", self.settings.clean_keep_files)
        cleanup_old(self.settings.clean_data_dir, "crashes_rejected_*.csv", self.settings.clean_keep_files)

    def quality(self) -> None:
        self._connect(need_lock=False)
        banner(log, "POST-LOAD QUALITY CHECKS on core + staging (manual run)")
        with self.conn.transaction():
            report = run_checks(lambda sql: db.query(self.conn, sql), context="manual")
            save_results(self.conn, self.run_id, report)
        log_summary(report)
        write_report(report, self.settings.profile_output_dir / "quality_report_manual.md", self.run_id,
                     "Quality Report - manual run of sql/quality_checks.sql")
        self.metrics["quality"] = self._quality_text(report)
        enforce(report)

    def counts(self) -> None:
        """Phase 4: read-only row counts + duplicate-key checks, for the idempotency demo.

        Runs sql/idempotency_check.sql (the same file people run with psql). The last line is
        Kestra's output syntax, so the counts also appear in the execution's Outputs tab.
        """
        self._connect(need_lock=False)
        banner(log, "ROW COUNTS + DUPLICATE-KEY CHECKS (sql/idempotency_check.sql, read-only)")
        rows = db.query(self.conn, IDEMPOTENCY_SQL.read_text(encoding="utf-8"))
        problems, outputs = [], {}
        for r in rows:
            n, rule = int(r["rows"]), r["expected_on_rerun"]
            ok = not ((rule == "must be 0" and n != 0) or (rule == "must be 1" and n != 1))
            log.info("  %-9s %-40s %-18s %10s  %s%s", r["layer"], r["object_name"], r["measure"], fmt_int(n),
                     rule, "" if ok else "  <-- PROBLEM")
            if not ok:
                problems.append(f"{r['object_name']} {r['measure']} = {n} ({rule})")
            outputs[re.sub(r"[^a-z0-9]+", "_", f"{r['object_name']}_{r['measure']}".lower()).strip("_")[:60]] = n
        print("::" + json.dumps({"outputs": outputs}) + "::", flush=True)  # Kestra task outputs
        self.metrics["counts"] = f"{len(rows)} measures, {len(problems)} problem(s)"
        if problems:
            raise RuntimeError("Integrity problem after the load: " + "; ".join(problems))
        log.info("No duplicate keys, no broken links: re-running the flow on the same data gives the same counts.")

    def bad_data_test(self) -> None:
        from .bad_data_test import run_bad_data_test

        self._connect(need_lock=True)
        run_bad_data_test(self.conn, self.settings, self.run_id, self.metrics)

    # ---- helpers -----------------------------------------------------------
    @staticmethod
    def _quality_text(report: QualityReport) -> str:
        checks = [r for r in report.results if r.status != "INFO"]
        return (f"{'PASS' if report.passed else 'FAIL'} ({sum(r.status == 'PASS' for r in checks)}/{len(checks)} "
                f"passed, {len(report.failed)} mandatory FAIL, {len(report.warnings)} warning)")

    @staticmethod
    def _quality_block(report: QualityReport) -> str:
        checks = [r for r in report.results if r.status != "INFO"]
        warn = ", ".join(f"{r.check_id} ({r.check_name}: {r.measured:g})" for r in report.warnings) or "none"
        return "\n".join([
            f"_Verified by the quality gate at {report.checked_at}. "
            "Full table: [`quality_report.md`](quality_report.md)._",
            "",
            f"- **{sum(r.status == 'PASS' for r in checks)} of {len(checks)} checks PASS**, "
            f"{len(report.failed)} mandatory FAIL, warnings: {warn}.",
        ])

    def _record_quality(self, report: QualityReport, title: str) -> None:
        """After a ROLLBACK the results are gone from the transaction - store them again."""
        self.metrics["quality"] = self._quality_text(report)
        try:
            save_results(self.conn, self.run_id, report)
            self.conn.execute("UPDATE staging.cleaning_runs SET quality_failed = %s, quality_warnings = %s "
                              "WHERE run_id = %s", (len(report.failed), len(report.warnings), self.run_id))
        except Exception as exc:  # noqa: BLE001
            log.warning("Could not store quality results: %s", exc)
        write_report(report, self.settings.profile_output_dir / "quality_report_failed.md", self.run_id, title)

    # ---- driver ------------------------------------------------------------
    def execute(self) -> int:
        banner(log, f"CHICAGO CRASHES PHASE 3 v{__version__} | command={self.command} | run_id={self.run_id}")
        log.info("Start (UTC): %s | database %s", self.started.isoformat(timespec="seconds"), self.settings.db_target)
        code, error = EXIT_OK, None
        try:
            {"transform": self.transform, "clean": self.clean_step, "load-core": self.load_core,
             "counts": self.counts, "quality": self.quality, "bad-data-test": self.bad_data_test}[self.command]()
        except PreLoadValidationError as exc:
            code, error = EXIT_VALIDATION, exc
            log.error("PIPELINE HALTED at pre-load validation: %s", exc)
            log.error("Nothing was written to core. Fix the cleaning step or the source, then run again.")
        except QualityCheckError as exc:
            code, error = EXIT_QUALITY, exc
            for r in exc.report.failed:  # name every failed rule right above the halt message
                log.error("FAILED RULE %s - %s", r.check_id, r.check_name)
            log.error("PIPELINE HALTED: %s", exc)
            if self.command in ("transform", "load-core"):
                log.error("The load was ROLLED BACK: core keeps its previous data; the views were not refreshed.")
        except KeyboardInterrupt as exc:
            code, error = 130, exc
            log.error("Interrupted by the user")
        except Exception as exc:  # noqa: BLE001
            code, error = EXIT_ERROR, exc
            log.error("FAILED: %s: %s", type(exc).__name__, exc)
            log.debug("Traceback:\n%s", traceback.format_exc())
        finally:
            self._finish(code, error)
        return code

    def _finish(self, code: int, error: BaseException | None) -> None:
        duration = round(time.monotonic() - self.t0 + self.prior_seconds, 1)
        # A failure in the downstream view step happens AFTER the commit: the data itself is valid.
        status = "SUCCESS" if code == EXIT_OK or (error is not None and self.failed_step == "analytics") else "FAILED"
        if self.conn is not None:
            try:
                if self.run_registered and self.command == "clean" and error is None:
                    # Phase 4: the run stays RUNNING until the load-core task finishes it.
                    self.conn.execute("UPDATE staging.cleaning_runs SET failed_step = NULL WHERE run_id = %s",
                                      (self.run_id,))
                elif self.run_registered:
                    self.conn.execute(
                        "UPDATE staging.cleaning_runs "
                        "SET status = CASE WHEN %s = 'SUCCESS' THEN status ELSE 'FAILED' END,"
                        " failed_step = %s, finished_at = now(), duration_seconds = %s, error_message = %s "
                        "WHERE run_id = %s",
                        (status, self.failed_step if error else None, duration,
                         None if error is None else f"{type(error).__name__}: {error}"[:2000], self.run_id))
                if self.lock_held:
                    db.release_load_lock(self.conn)
            except Exception as exc:  # noqa: BLE001
                log.warning("Could not update staging.cleaning_runs: %s", exc)
            finally:
                self.conn.close()
        if error is not None and self.clean is not None and self.failed_step != "analytics":
            try:  # keep the evidence of the failed run without overwriting the last good report
                for path in write_cleaning_report(self.clean, self.run_id, self.settings.profile_output_dir,
                                                  failed=True):
                    log.info("Cleaning report of the FAILED run written: %s", path)
            except OSError as exc:
                log.warning("Could not write the failed-run cleaning report: %s", exc)
        s = self.clean.stats if self.clean else None
        rows = [
            ("Run ID", self.run_id), ("Command", self.command),
            ("Status", "SUCCESS" if code == EXIT_OK else "FAILED"), ("Exit code", code),
            ("Duration", fmt_duration(duration)),
            ("Raw rows read", fmt_int(s.raw_rows) if s else "n/a"),
            ("Clean rows", fmt_int(s.clean_rows) if s else "n/a"),
            ("Rejected rows",
             f"{fmt_int(s.rejected_rows)} (duplicates {fmt_int(s.duplicate_rows_removed)})" if s else "n/a"),
            ("Pre-load validation", self.metrics["pre_load_validation"]),
            ("Rows loaded in core", fmt_int(self.metrics.get("rows_loaded"))),
            ("Post-load quality", self.metrics["quality"]),
            ("Analytical views", self.metrics["analytics"]),
        ]
        if "handoff" in self.metrics:
            rows.append(("Hand-off for load-core", self.metrics["handoff"]))
        if "counts" in self.metrics:
            rows.append(("Row-count checks", self.metrics["counts"]))
        if error is not None:
            rows += [("Failed step", self.failed_step or self.command),
                     ("Error", f"{type(error).__name__}: {error}"[:300])]
        summary_block(log, "PHASE 3 SUMMARY", rows)
        try:
            self.settings.log_dir.mkdir(parents=True, exist_ok=True)
            with open(self.settings.log_dir / "runs.jsonl", "a", encoding="utf-8") as fh:
                fh.write(json.dumps({k.lower().replace(" ", "_"): v for k, v in rows}, default=str) + "\n")
        except OSError as exc:
            log.warning("Could not write logs/runs.jsonl: %s", exc)
