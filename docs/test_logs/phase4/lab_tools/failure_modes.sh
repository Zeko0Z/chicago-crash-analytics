#!/bin/bash
# LAB-ONLY: failure modes of the split Cleaning -> PostgreSQL Loading tasks (Phase 4 code).
cd /home/claude/p4lab && source lab_env_flow.sh
REPO=/home/claude/p4/chicago-crash-analytics
python3 flow_runner.py $REPO/flows/main_pipeline.yaml ingestion_mode=reuse_last_file >/dev/null 2>&1  # refresh mirror + good state
M=/home/claude/p4lab/opt/chicago; cd $M
PIPE="python3 -m scripts.main"
Q="psql -h 127.0.0.1 -p 55432 -U crash_admin -d chicago_crashes -At"
snap() { $Q -c "SELECT (SELECT count(*) FROM staging.crashes_raw)||' raw / '||(SELECT count(*) FROM core.crashes)||' core / '||(SELECT count(*) FROM core.weather_condition)||' weather'"; }
lastrun() { $Q -c "SELECT status||' | failed_step='||coalesce(failed_step,'-')||' | '||left(coalesce(error_message,'-'),150) FROM staging.cleaning_runs ORDER BY started_at DESC LIMIT 1"; }
echo "state before tests: $(snap)"

echo "T1 load-core again after a successful run (nothing new to load)"
$PIPE load-core > /tmp/t1.log 2>&1; echo "   exit=$?  $(grep -o 'already loaded.*' /tmp/t1.log | head -1 | cut -c1-110)"; echo "   data: $(snap)"

echo "T2 clean, then a new ingestion changes staging.crashes_raw, then load-core"
$PIPE clean > /dev/null 2>&1; $PIPE load --skip-profile > /dev/null 2>&1
$PIPE load-core > /tmp/t2.log 2>&1; echo "   exit=$?  $(grep -o 'staging.crashes_raw changed.\{0,60\}' /tmp/t2.log | head -1)"; echo "   run: $(lastrun)"; echo "   data: $(snap)"

echo "T3 clean, then the clean CSV is modified before load-core"
$PIPE clean > /dev/null 2>&1; f=$(ls -t data/clean/crashes_clean_*.csv | head -1); echo "x" >> $f
$PIPE load-core > /tmp/t3.log 2>&1; echo "   exit=$?  $(grep -o 'changed after cleaning (SHA-256 differs)' /tmp/t3.log | head -1)"; echo "   run: $(lastrun)"; echo "   data: $(snap)"

echo "T4 bad value reaches the load (simulated cleaning bug + matching checksum) -> Gate 2 must ROLL BACK"
$PIPE clean > /dev/null 2>&1; f=$(ls -t data/clean/crashes_clean_*.csv | head -1)
python3 - "$f" << 'PY'
import csv, hashlib, json, sys
from pathlib import Path
p = Path(sys.argv[1]); rows = list(csv.reader(p.open(newline="", encoding="utf-8")))
i = rows[0].index("damage"); rows[5][i] = "OVER $9,999 (unknown band)"
with p.open("w", newline="", encoding="utf-8") as fh: csv.writer(fh, lineterminator="\n").writerows(rows)
h = p.parent / "handoff_latest.json"; d = json.loads(h.read_text())
d["clean_sha256"] = hashlib.sha256(p.read_bytes()).hexdigest(); h.write_text(json.dumps(d))
PY
$PIPE load-core > /tmp/t4.log 2>&1; echo "   exit=$?"; grep -E "FAILED RULE|ROLLED BACK" /tmp/t4.log | cut -c48-170 | sed 's/^/   /'; echo "   run: $(lastrun)"; echo "   data: $(snap)"

echo "T5 recovery: clean + load-core again"
$PIPE clean > /dev/null 2>&1; $PIPE load-core > /tmp/t5.log 2>&1; echo "   exit=$?  $(grep -o 'COMMIT: core.crashes now holds [0-9,]* clean rows' /tmp/t5.log)"; echo "   run: $(lastrun)"; echo "   data: $(snap)"
