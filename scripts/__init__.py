"""Chicago Traffic Crash Analytics - Phase 2 Python ingestion package.

Modules
-------
config        reads settings from environment variables / .env
logger        console + file logging
columns       the 49-column contract between the CSV export and staging.crashes_raw
extract       downloads the official CSV export into data/raw (the landing zone)
database      PostgreSQL connection, run log, safety checks
load_staging  bulk-loads the landing file into staging.crashes_raw with COPY
profiling     read-only data profiling of staging.crashes_raw
main          command-line entry point: python -m scripts.main <command>
"""

__version__ = "2.0.0"
