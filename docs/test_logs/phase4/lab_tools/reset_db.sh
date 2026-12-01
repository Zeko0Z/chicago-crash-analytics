# LAB-ONLY: a fresh database, initialised like the postgres container's docker-entrypoint-initdb.d
set -e
export PGPASSWORD='lab_only_password'
P="psql -q -v ON_ERROR_STOP=1 -h 127.0.0.1 -p 55432 -U crash_admin"
$P -d postgres -c "DROP DATABASE IF EXISTS chicago_crashes" -c "CREATE DATABASE chicago_crashes"
for f in schema views ingestion_runs phase3_schema; do $P -d chicago_crashes -f /home/claude/p4/chicago-crash-analytics/sql/$f.sql >/dev/null; done
rm -rf /home/claude/p4lab/opt
echo "fresh database chicago_crashes ready"
