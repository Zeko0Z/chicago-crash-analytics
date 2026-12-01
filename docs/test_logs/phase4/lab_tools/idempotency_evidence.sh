#!/bin/bash
# LAB-ONLY: Demo B (idempotency) and Demo C (failure) sequence, on a fresh database.
cd /home/claude/p4lab && source lab_env_flow.sh
REPO=/home/claude/p4/chicago-crash-analytics
Q="psql -h 127.0.0.1 -p 55432 -U crash_admin -d chicago_crashes"
counts() { $Q -f $REPO/sql/idempotency_check.sql > evidence/$1.txt; echo "--- $1"; cat evidence/$1.txt; }
bash reset_db.sh
counts counts_0_fresh_database
for i in 1 2; do
  python3 flow_runner.py $REPO/flows/main_pipeline.yaml ingestion_mode=download > evidence/exec_${i}_main_pipeline_download.log 2>&1
  echo "execution $i (download): exit=$?"; sed -n '/=== EXECUTION/,/row_counts  /p' evidence/exec_${i}_main_pipeline_download.log
  counts counts_${i}_after_execution_${i}
done
python3 flow_runner.py $REPO/flows/main_pipeline.yaml ingestion_mode=reuse_last_file > evidence/exec_3_main_pipeline_reuse_last_file.log 2>&1
echo "execution 3 (reuse_last_file): exit=$?"; counts counts_3_after_execution_3
echo "=== diff of the 'rows' columns, execution 1 vs 2 vs 3 (audit rows excepted) ==="
diff <(grep -v audit evidence/counts_1_after_execution_1.txt) <(grep -v audit evidence/counts_2_after_execution_2.txt) && echo "1 vs 2: IDENTICAL"
diff <(grep -v audit evidence/counts_2_after_execution_2.txt) <(grep -v audit evidence/counts_3_after_execution_3.txt) && echo "2 vs 3: IDENTICAL"
echo "=== direct duplicate-key queries ==="
$Q -c "SELECT count(*) AS raw_rows, count(DISTINCT crash_record_id) AS raw_distinct_ids FROM staging.crashes_raw" \
   -c "SELECT count(*) AS core_rows, count(DISTINCT crash_record_id) AS core_distinct_ids FROM core.crashes" \
   -c "SELECT crash_record_id, count(*) FROM core.crashes GROUP BY 1 HAVING count(*) > 1" \
   -c "SELECT weather_condition_name, count(*) FROM core.weather_condition GROUP BY 1 HAVING count(*) > 1" \
   -c "SELECT run_id, status, failed_step, raw_rows, clean_rows, rejected_rows FROM staging.cleaning_runs ORDER BY started_at" \
   -c "SELECT run_id, status, rows_loaded FROM staging.ingestion_runs ORDER BY started_at" > evidence/direct_queries.txt 2>&1
cat evidence/direct_queries.txt
