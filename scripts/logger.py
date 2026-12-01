"""Logging set-up: readable console output plus a rotating log file.

Console (what you see in `docker compose run` / the terminal):
    2026-11-21 09:45:12 UTC | INFO    | extract  | Downloaded 512.3 MB ...

File logs/ingestion.log: the same lines plus DEBUG details and full error
tracebacks, so the console stays clean during a live demo.

All messages are plain ASCII so they also print correctly in the Windows console.
"""

from __future__ import annotations

import logging
import sys
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOG_FORMAT = "%(asctime)s UTC | %(levelname)-7s | %(name)-9s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"
LINE = "=" * 72


class _UtcFormatter(logging.Formatter):
    converter = time.gmtime  # log times in UTC, same zone as _loaded_at


def setup_logging(level: str = "INFO", log_dir: Path | None = None) -> Path | None:
    """Configure the root logger. Returns the log file path (or None)."""
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(logging.DEBUG)

    formatter = _UtcFormatter(LOG_FORMAT, DATE_FORMAT)

    # stdout for normal lines, stderr for ERROR lines. Phase 4: Kestra shows stdout as INFO
    # and stderr as ERROR, so a failed task's error lines are highlighted in the Logs tab.
    console = logging.StreamHandler(sys.stdout)
    console.setLevel(getattr(logging, level.upper(), logging.INFO))
    console.addFilter(lambda record: record.levelno < logging.ERROR)
    console.setFormatter(formatter)
    root.addHandler(console)
    errors = logging.StreamHandler(sys.stderr)
    errors.setLevel(logging.ERROR)
    errors.setFormatter(formatter)
    root.addHandler(errors)

    # Libraries are noisy at DEBUG level; keep them at WARNING.
    for noisy in ("urllib3", "requests", "psycopg"):
        logging.getLogger(noisy).setLevel(logging.WARNING)

    log_file: Path | None = None
    if log_dir is not None:
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            log_file = log_dir / "ingestion.log"
            file_handler = RotatingFileHandler(log_file, maxBytes=5_000_000, backupCount=5, encoding="utf-8")
            file_handler.setLevel(logging.DEBUG)
            file_handler.setFormatter(formatter)
            root.addHandler(file_handler)
        except OSError as exc:  # e.g. read-only folder: keep console logging only
            logging.getLogger("pipeline").warning("File logging disabled (%s): %s", log_dir, exc)
            log_file = None
    return log_file


def banner(logger: logging.Logger, title: str) -> None:
    logger.info(LINE)
    logger.info(title)
    logger.info(LINE)


def summary_block(logger: logging.Logger, title: str, rows: list[tuple[str, object]]) -> None:
    """Print an aligned key/value block, e.g. the final pipeline summary."""
    width = max(len(k) for k, _ in rows) if rows else 0
    logger.info(LINE)
    logger.info(title)
    logger.info("-" * 72)
    for key, value in rows:
        logger.info("%s : %s", key.ljust(width), value)
    logger.info(LINE)


def fmt_int(value: int | None) -> str:
    return "n/a" if value is None else f"{value:,}"


def fmt_bytes(num: int | None) -> str:
    if num is None:
        return "n/a"
    return f"{num / 1_048_576:,.1f} MB"


def fmt_duration(seconds: float | None) -> str:
    if seconds is None:
        return "n/a"
    minutes, secs = divmod(seconds, 60)
    if minutes >= 1:
        return f"{int(minutes)}m {secs:04.1f}s"
    return f"{secs:.1f}s"
