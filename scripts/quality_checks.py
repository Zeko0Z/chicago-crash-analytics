"""POST-LOAD QUALITY CHECKS (Phase 3, gate 2): run sql/quality_checks.sql and enforce it.

The SQL file returns one row per rule with a PASS/FAIL status (thresholds are in the SQL).
This module:
  1. runs the SQL against a chosen schema (search_path): the real model
     ("core, staging") or the isolated bad-data test schema ("qa_test");
  2. prints a validation summary with PASS / FAIL / INFO for every check;
  3. raises QualityCheckError when any MANDATORY check fails -> the caller rolls back
     the load and the process exits with code 3. A failed pipeline never reports success.

Rules, thresholds and their justification: DATA_QUALITY.md.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT

log = logging.getLogger("quality")

QUALITY_SQL = PROJECT_ROOT / "sql" / "quality_checks.sql"
PRODUCTION_SEARCH_PATH = "core, staging, public"

QueryFn = Callable[[str], list[dict[str, Any]]]


@dataclass
class CheckResult:
    check_id: str
    category: str
    check_name: str
    severity: str  # MANDATORY / WARNING / INFO
    measured: float | None
    threshold: float | None
    unit: str
    status: str  # PASS / FAIL / INFO


@dataclass
class QualityReport:
    context: str  # transform-gate / manual / bad-data-test
    target: str  # search_path that was checked
    results: list[CheckResult] = field(default_factory=list)
    checked_at: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat(timespec="seconds"))

    @property
    def failed(self) -> list[CheckResult]:
        """Mandatory checks that failed -> the pipeline must halt."""
        return [r for r in self.results if r.status == "FAIL" and r.severity == "MANDATORY"]

    @property
    def warnings(self) -> list[CheckResult]:
        return [r for r in self.results if r.status == "FAIL" and r.severity == "WARNING"]

    @property
    def passed(self) -> bool:
        return not self.failed

    def as_dict(self) -> dict:
        return {"context": self.context, "target": self.target, "checked_at": self.checked_at,
                "passed": self.passed, "results": [asdict(r) for r in self.results]}


class QualityCheckError(Exception):
    """One or more MANDATORY post-load quality checks failed."""

    def __init__(self, report: QualityReport) -> None:
        self.report = report
        names = ", ".join(f"{r.check_id} ({r.check_name}: measured {_fmt(r.measured)} > allowed {_fmt(r.threshold)})"
                          for r in report.failed)
        super().__init__(f"{len(report.failed)} mandatory quality check(s) FAILED: {names}")


def _num(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return float(value)


def _fmt(value: float | None) -> str:
    if value is None:
        return "n/a"
    return f"{value:,.0f}" if float(value).is_integer() else f"{value:,.4f}".rstrip("0")


def run_checks(run_query: QueryFn, *, search_path: str = PRODUCTION_SEARCH_PATH,
               context: str = "manual", extra: list[CheckResult] | None = None) -> QualityReport:
    """Execute sql/quality_checks.sql with the given search_path and collect the results.

    Must be called inside a transaction (SET LOCAL only lasts until its end).
    """
    run_query(f"SET LOCAL search_path TO {search_path}")
    try:
        rows = run_query(QUALITY_SQL.read_text(encoding="utf-8"))
    finally:
        run_query("SET LOCAL search_path TO DEFAULT")
    report = QualityReport(context=context, target=search_path)
    for r in rows:
        report.results.append(CheckResult(
            check_id=r["check_id"], category=r["category"], check_name=r["check_name"], severity=r["severity"],
            measured=_num(r["measured"]), threshold=_num(r["threshold"]), unit=r["unit"], status=r["status"]))
    report.results.extend(extra or [])
    report.results.sort(key=lambda x: x.check_id)
    return report


def log_summary(report: QualityReport, logger: logging.Logger = log) -> None:
    """Validation summary: one line per check with PASS / FAIL / INFO."""
    logger.info("Post-load quality checks on [%s] (%s):", report.target, report.context)
    for r in report.results:
        if r.status == "INFO":
            logger.info("  [INFO] %-4s %-70s %s %s", r.check_id, r.check_name[:70], _fmt(r.measured), r.unit)
            continue
        shown = "WARN" if r.status == "FAIL" and r.severity == "WARNING" else r.status  # warnings never halt
        line = (f"  [{shown}] {r.check_id:<4} {r.check_name[:70]:<70} measured={_fmt(r.measured)} "
                f"allowed<={_fmt(r.threshold)} {r.unit} ({r.severity})")
        if r.status == "FAIL" and r.severity == "MANDATORY":
            logger.error(line)
        elif r.status == "FAIL":
            logger.warning(line)
        else:
            logger.info(line)
    total = [r for r in report.results if r.status != "INFO"]
    logger.info("Result: %d checks, %d PASS, %d FAIL (mandatory), %d WARNING", len(total),
                sum(r.status == "PASS" for r in total), len(report.failed), len(report.warnings))


def enforce(report: QualityReport) -> None:
    """Fail fast: raise when a mandatory check failed."""
    if report.failed:
        raise QualityCheckError(report)


def save_results(conn: Any, run_id: str, report: QualityReport) -> None:
    """Store the results in staging.quality_check_results (one row per check)."""
    with conn.cursor() as cur:
        for r in report.results:
            cur.execute(
                """
                INSERT INTO staging.quality_check_results
                    (run_id, context, check_id, category, check_name, severity, measured, threshold, unit, status)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                ON CONFLICT (run_id, check_id) DO UPDATE
                SET status = EXCLUDED.status, measured = EXCLUDED.measured, checked_at = now()
                """,
                (run_id, report.context, r.check_id, r.category, r.check_name, r.severity,
                 r.measured, r.threshold, r.unit, r.status),
            )


def write_report(report: QualityReport, path: Path, run_id: str, title: str) -> Path:
    """Markdown copy of the validation summary (docs/quality_report.md / bad_data_test_report.md)."""
    lines = [
        f"# {title}",
        "",
        "> Generated automatically by `scripts/quality_checks.py`. "
        "Rules and thresholds: [DATA_QUALITY.md](../DATA_QUALITY.md).",
        "",
        f"- **Run id:** `{run_id}`",
        f"- **Checked:** {report.checked_at} on search_path `{report.target}` ({report.context})",
        f"- **Overall:** {'PASS - all mandatory checks passed' if report.passed else 'FAIL - pipeline halted'}"
        f" ({len(report.failed)} mandatory FAIL, {len(report.warnings)} warning(s))",
        "",
        "| Check | Category | Rule | Severity | Measured | Allowed | Unit | Status |",
        "|---|---|---|---|---:|---:|---|---|",
    ]
    for r in report.results:
        if r.status == "FAIL" and r.severity == "WARNING":
            status = "WARN (logged, no halt)"
        else:
            status = f"**{r.status}**" if r.status == "FAIL" else r.status
        allowed = "" if r.threshold is None else f"<= {_fmt(r.threshold)}"
        lines.append(f"| {r.check_id} | {r.category} | {r.check_name} | {r.severity} | {_fmt(r.measured)} | "
                     f"{allowed} | {r.unit} | {status} |")
    lines.append("")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")
    return path
