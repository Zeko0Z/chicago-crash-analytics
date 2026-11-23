"""Pipeline settings, read from environment variables.

Inside Docker the variables come from docker-compose.yml (which reads .env).
When you run the scripts directly on your computer, python-dotenv loads the
project's .env file. Real environment variables always win over .env.

No password or token is written in this file. Secrets only come from the
environment.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent

# Official source (City of Chicago Data Portal, dataset 85ca-t3if).
DATASET_ID = "85ca-t3if"
SOCRATA_DOMAIN = "https://data.cityofchicago.org"
DEFAULT_CSV_URL = f"{SOCRATA_DOMAIN}/api/views/{DATASET_ID}/rows.csv?accessType=DOWNLOAD"
DEFAULT_COUNT_URL = f"{SOCRATA_DOMAIN}/resource/{DATASET_ID}.json?$select=count(*)"
DEFAULT_METADATA_URL = f"{SOCRATA_DOMAIN}/api/views/{DATASET_ID}.json"


class ConfigError(Exception):
    """A required setting is missing or has an invalid value."""


def _get(name: str, default: str | None = None) -> str | None:
    value = os.getenv(name)
    if value is None or value.strip() == "":
        return default
    return value.strip()


def _get_int(name: str, default: int, minimum: int = 0) -> int:
    raw = _get(name)
    if raw is None:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a whole number, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _get_float(name: str, default: float) -> float:
    raw = _get(name)
    if raw is None:
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc


def _get_bool(name: str, default: bool) -> bool:
    raw = _get(name)
    if raw is None:
        return default
    if raw.lower() in {"1", "true", "yes", "y", "on"}:
        return True
    if raw.lower() in {"0", "false", "no", "n", "off"}:
        return False
    raise ConfigError(f"{name} must be true or false, got {raw!r}")


def _get_path(name: str, default: Path) -> Path:
    raw = _get(name)
    path = Path(raw) if raw else default
    return path if path.is_absolute() else (PROJECT_ROOT / path)


@dataclass(frozen=True)
class Settings:
    # --- PostgreSQL --------------------------------------------------------
    db_host: str
    db_port: int
    db_name: str
    db_user: str
    db_password: str = field(repr=False)  # never printed
    db_connect_timeout: int = 10
    db_connect_retries: int = 5

    # --- Source ------------------------------------------------------------
    source_csv_url: str = DEFAULT_CSV_URL
    source_count_url: str = DEFAULT_COUNT_URL
    source_metadata_url: str = DEFAULT_METADATA_URL
    socrata_app_token: str | None = field(default=None, repr=False)

    # --- HTTP --------------------------------------------------------------
    http_connect_timeout: int = 15
    http_read_timeout: int = 300
    http_max_retries: int = 3
    http_backoff_seconds: float = 5.0

    # --- Files and logs ----------------------------------------------------
    raw_data_dir: Path = PROJECT_ROOT / "data" / "raw"
    raw_keep_files: int = 3
    log_dir: Path = PROJECT_ROOT / "logs"
    log_level: str = "INFO"
    profile_output_dir: Path = PROJECT_ROOT / "docs"

    # --- Load safety -------------------------------------------------------
    ignore_unknown_columns: bool = False
    load_min_row_ratio: float = 0.9

    # --- Phase 3: cleaning / validation ----------------------------------------
    clean_data_dir: Path = PROJECT_ROOT / "data" / "clean"
    clean_keep_files: int = 2
    max_reject_ratio: float = 0.01   # pre-load + post-load threshold: at most 1 % of raw rows rejected

    @property
    def db_target(self) -> str:
        """host:port/database - safe to print (no password)."""
        return f"{self.db_host}:{self.db_port}/{self.db_name}"


def load_settings(env_file: Path | None = None) -> Settings:
    """Build Settings from the environment (and .env when present)."""
    load_dotenv(env_file or PROJECT_ROOT / ".env", override=False)

    missing = [n for n in ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB") if _get(n) is None]
    if missing:
        raise ConfigError(
            f"Missing required setting(s): {', '.join(missing)}. "
            "Copy .env.example to .env and fill in the values."
        )

    # DB_HOST / DB_PORT are the address the *Python process* uses.
    #   Inside Docker  : DB_HOST=postgres (service name), DB_PORT=5432 (set in docker-compose.yml)
    #   On your laptop : DB_HOST=localhost, DB_PORT=POSTGRES_PORT from .env
    db_port_default = _get_int("POSTGRES_PORT", 5432, minimum=1)

    level = (_get("LOG_LEVEL", "INFO") or "INFO").upper()
    if level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        raise ConfigError(f"LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR, got {level!r}")

    ratio = _get_float("LOAD_MIN_ROW_RATIO", 0.9)
    if not 0.0 <= ratio <= 1.0:
        raise ConfigError(f"LOAD_MIN_ROW_RATIO must be between 0 and 1, got {ratio}")
    reject_ratio = _get_float("MAX_REJECT_RATIO", 0.01)
    if not 0.0 <= reject_ratio <= 1.0:
        raise ConfigError(f"MAX_REJECT_RATIO must be between 0 and 1, got {reject_ratio}")

    return Settings(
        db_host=_get("DB_HOST", "localhost") or "localhost",
        db_port=_get_int("DB_PORT", db_port_default, minimum=1),
        db_name=_get("POSTGRES_DB") or "",
        db_user=_get("POSTGRES_USER") or "",
        db_password=_get("POSTGRES_PASSWORD") or "",
        db_connect_timeout=_get_int("DB_CONNECT_TIMEOUT", 10, minimum=1),
        db_connect_retries=_get_int("DB_CONNECT_RETRIES", 5, minimum=1),
        source_csv_url=_get("SOURCE_CSV_URL", DEFAULT_CSV_URL) or DEFAULT_CSV_URL,
        source_count_url=_get("SOURCE_COUNT_URL", DEFAULT_COUNT_URL) or DEFAULT_COUNT_URL,
        source_metadata_url=_get("SOURCE_METADATA_URL", DEFAULT_METADATA_URL) or DEFAULT_METADATA_URL,
        socrata_app_token=_get("SOCRATA_APP_TOKEN"),
        http_connect_timeout=_get_int("HTTP_CONNECT_TIMEOUT", 15, minimum=1),
        http_read_timeout=_get_int("HTTP_READ_TIMEOUT", 300, minimum=1),
        http_max_retries=_get_int("HTTP_MAX_RETRIES", 3, minimum=1),
        http_backoff_seconds=_get_float("HTTP_BACKOFF_SECONDS", 5.0),
        raw_data_dir=_get_path("RAW_DATA_DIR", PROJECT_ROOT / "data" / "raw"),
        raw_keep_files=_get_int("RAW_KEEP_FILES", 3, minimum=0),
        log_dir=_get_path("LOG_DIR", PROJECT_ROOT / "logs"),
        log_level=level,
        profile_output_dir=_get_path("PROFILE_OUTPUT_DIR", PROJECT_ROOT / "docs"),
        ignore_unknown_columns=_get_bool("IGNORE_UNKNOWN_COLUMNS", False),
        load_min_row_ratio=ratio,
        clean_data_dir=_get_path("CLEAN_DATA_DIR", PROJECT_ROOT / "data" / "clean"),
        clean_keep_files=_get_int("CLEAN_KEEP_FILES", 2, minimum=0),
        max_reject_ratio=reject_ratio,
    )
