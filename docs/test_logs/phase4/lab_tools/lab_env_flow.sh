# LAB-ONLY: the variables docker-compose.yml gives the Kestra container (+ fake portal URLs)
export PYTHONPATH=/home/claude/p4lab/shim
export DB_HOST=127.0.0.1 DB_PORT=55432 POSTGRES_USER=crash_admin POSTGRES_PASSWORD='lab_only_password' POSTGRES_DB=chicago_crashes
export SOURCE_CSV_URL=http://127.0.0.1:18080/rows.csv SOURCE_COUNT_URL=http://127.0.0.1:18080/count.json SOURCE_METADATA_URL=http://127.0.0.1:18080/meta.json
export HTTP_BACKOFF_SECONDS=0 TZ=UTC LOG_LEVEL=INFO MAX_REJECT_RATIO=0.01 CLEAN_KEEP_FILES=2 RAW_KEEP_FILES=3 LOAD_MIN_ROW_RATIO=0.9
export NO_PROXY=127.0.0.1,localhost no_proxy=127.0.0.1,localhost PGPASSWORD='lab_only_password'
unset RAW_DATA_DIR CLEAN_DATA_DIR PROFILE_OUTPUT_DIR LOG_DIR
