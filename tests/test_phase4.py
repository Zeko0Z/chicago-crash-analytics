"""Phase 4 (Kestra orchestration): hand-off between the split tasks, flow files, Compose wiring.

No database and no Kestra needed. The flow / Compose checks parse the YAML files with PyYAML
when it is installed (it is not a pipeline dependency, so those tests are skipped otherwise).
"""

from __future__ import annotations

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from scripts.cleaning import CleaningStats
from scripts.main import PHASE3_COMMANDS, parse_args
from scripts.transformation import (HANDOFF_FILE, CleanOutput, HandoffError, file_sha256, read_handoff,
                                    stats_from_dict, stats_to_dict, write_handoff)

ROOT = Path(__file__).resolve().parent.parent
FLOW_ORDER = ["ingestion", "cleaning", "postgres_loading", "sql_quality_checks", "row_counts"]


# --------------------------------------------------------------------------- CLI
@pytest.mark.parametrize("command", ["clean", "load-core", "counts"])
def test_new_commands_are_parsed_and_routed_to_the_transform_pipeline(command):
    assert parse_args([command]).command == command
    assert command in PHASE3_COMMANDS


# --------------------------------------------------------------------------- hand-off
def _stats() -> CleaningStats:
    s = CleaningStats(raw_rows=10, clean_rows=9)
    s.rejected.update({"C03_DUPLICATE_EXACT": 1})
    s.fix("V05_SPEED_ZERO", "posted_speed_limit")
    s.raw_filled.update({"weather_condition": 9})
    s.clean_filled.update({"weather_condition": 9})
    return s


def test_cleaning_stats_survive_the_json_round_trip():
    s = _stats()
    back = stats_from_dict(json.loads(json.dumps(stats_to_dict(s))))
    assert back.as_dict() == s.as_dict()
    assert back.fixes_by_column == Counter({("V05_SPEED_ZERO", "posted_speed_limit"): 1})


def test_handoff_is_written_atomically_and_read_back(tmp_path: Path):
    clean, rejected = tmp_path / "crashes_clean_r1.csv", tmp_path / "crashes_rejected_r1.csv"
    clean.write_text("a,b\n1,2\n", encoding="utf-8")
    rejected.write_text("run_id\n", encoding="utf-8")
    out = CleanOutput(clean, rejected, _stats(), "crashes_x.csv", None)
    fp = {"rows": 10, "source_file": "crashes_x.csv", "loaded_at": "2026-11-29 10:00:00+00:00"}
    path = write_handoff(out, "r1", fp, "PASS (10/10 checks)", 1.23)
    assert path.name == HANDOFF_FILE and not list(tmp_path.glob("*.tmp"))
    h = read_handoff(tmp_path)
    assert h["run_id"] == "r1" and h["raw_fingerprint"] == fp
    assert h["clean_sha256"] == file_sha256(clean) and h["rejected_file"] == rejected.name
    assert stats_from_dict(h["stats"]).clean_rows == 9


def test_missing_handoff_gives_a_clear_error(tmp_path: Path):
    with pytest.raises(HandoffError, match="run the cleaning step first"):
        read_handoff(tmp_path)


def test_unreadable_handoff_gives_a_clear_error(tmp_path: Path):
    (tmp_path / HANDOFF_FILE).write_text("{not json", encoding="utf-8")
    with pytest.raises(HandoffError, match="cannot be read"):
        read_handoff(tmp_path)


# --------------------------------------------------------------------------- SQL
def test_idempotency_check_sql_is_one_read_only_statement():
    sql = (ROOT / "sql" / "idempotency_check.sql").read_text(encoding="utf-8")
    code = "\n".join(line.split("--", 1)[0] for line in sql.splitlines())
    assert code.count(";") == 1
    assert not re.search(r"\b(INSERT|UPDATE|DELETE|TRUNCATE|DROP|ALTER|CREATE)\b", code, re.IGNORECASE)


# --------------------------------------------------------------------------- Kestra flow files
def _yaml():
    """PyYAML + the repository files. Inside the pipeline image (no PyYAML, no flows/) these tests skip."""
    if not (ROOT / "flows").is_dir() or not (ROOT / "docker-compose.yml").exists():
        pytest.skip("flows/ and docker-compose.yml are not in this copy of the project (e.g. the Docker image)")
    return pytest.importorskip("yaml")


def _flow(name: str) -> dict:
    return _yaml().safe_load((ROOT / "flows" / name).read_text(encoding="utf-8"))


def _subcommand(command: str) -> list[str]:
    """'cd ... && python -m scripts.main load-core && cp ...' -> ['load-core']"""
    part = command.split("scripts.main", 1)[1].split("&&", 1)[0]
    return part.split()


def test_main_pipeline_runs_the_four_steps_in_strict_order_then_the_counts():
    flow = _flow("main_pipeline.yaml")
    assert flow["id"] == "main_pipeline" and flow["namespace"] == "chicago.crashes"
    assert [t["id"] for t in flow["tasks"]] == FLOW_ORDER
    assert flow["concurrency"]["limit"] == 1


def test_every_command_task_runs_an_existing_cli_command_with_the_process_runner():
    for name in ("main_pipeline.yaml", "main_failure_demo.yaml"):
        for task in _flow(name)["tasks"] + _flow(name).get("errors", []):
            if task["type"] != "io.kestra.plugin.scripts.shell.Commands":
                continue
            assert task["taskRunner"]["type"] == "io.kestra.plugin.core.runner.Process"
            assert "timeout" in task
            for command in task["commands"]:
                assert "{{ vars.pipeline }}" in command
                args = _subcommand(command.replace("{{ vars.pipeline }}", "cd /opt/chicago && python -m scripts.main"))
                if args[0].startswith("{{"):  # ingestion: run or load, chosen by the input
                    assert args[0] == "{{" and "'load' : 'run'" in command
                    continue
                assert parse_args(args).command == args[0]


def test_schedule_trigger_is_documented_and_does_not_replay_missed_runs():
    (trigger,) = _flow("main_pipeline.yaml")["triggers"]
    assert trigger["type"] == "io.kestra.plugin.core.trigger.Schedule"
    assert len(trigger["cron"].split()) == 5 and trigger["timezone"] == "Africa/Cairo"
    assert trigger["recoverMissedSchedules"] == "NONE"


def test_flow_files_load_into_the_open_source_tenant_and_hold_no_secret():
    _yaml()
    for path in (ROOT / "flows").glob("*.yaml"):
        assert path.name.startswith("main_"), "Kestra local flow sync maps the file-name prefix to the tenant"
        text = path.read_text(encoding="utf-8").lower()
        assert not re.search(r"password\s*[:=]", text) and "secret(" not in text


def test_failure_demo_fails_on_the_isolated_bad_data_test_only():
    flow = _flow("main_failure_demo.yaml")
    commands = [c for t in flow["tasks"] if t["type"].endswith("Commands") for c in t["commands"]]
    assert any(c.endswith("bad-data-test") for c in commands)
    assert not any(re.search(r"\b(run|load|clean|load-core|transform)\b\s*$", c) for c in commands)


# --------------------------------------------------------------------------- Compose
def test_kestra_service_is_wired_into_the_existing_compose_project():
    compose = _yaml().safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    for name in ("postgres", "pgadmin", "ingestion", "transform", "kestra", "kestra_postgres"):
        assert name in services
    kestra = services["kestra"]
    assert kestra["networks"] == ["crashes_net"] == services["postgres"]["networks"]
    assert kestra["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert kestra["environment"]["DB_HOST"] == "postgres"
    assert "./flows:/app/flows" in kestra["volumes"] and "./scripts:/opt/chicago/scripts:ro" in kestra["volumes"]
    assert kestra["ports"][0].startswith("127.0.0.1:")
    for key, value in kestra["environment"].items():
        if "PASSWORD" in key:
            assert str(value).startswith("${"), key
    assert re.search(r"password: \"?\$\{KESTRA_DB_PASSWORD", kestra["environment"]["KESTRA_CONFIGURATION"])


def test_kestra_image_is_pinned():
    if not (ROOT / "Dockerfile.kestra").exists():
        pytest.skip("Dockerfile.kestra is not in the Docker image")
    first = next(line for line in (ROOT / "Dockerfile.kestra").read_text().splitlines() if line.startswith("FROM"))
    assert re.fullmatch(r"FROM kestra/kestra:v\d+\.\d+\.\d+", first)
