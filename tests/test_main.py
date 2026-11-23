import json

from scripts.main import main, parse_args


def test_default_command_is_run():
    assert parse_args([]).command == "run"
    assert parse_args(["load", "--file", "x.csv"]).file.name == "x.csv"


def _env(monkeypatch, settings, tmp_path):
    values = {
        "POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d",
        "SOURCE_CSV_URL": settings.source_csv_url, "SOURCE_COUNT_URL": settings.source_count_url,
        "SOURCE_METADATA_URL": settings.source_metadata_url, "RAW_DATA_DIR": str(tmp_path / "raw"),
        "LOG_DIR": str(tmp_path / "logs"), "HTTP_BACKOFF_SECONDS": "0",
    }
    for k, v in values.items():
        monkeypatch.setenv(k, v)


def test_extract_command_end_to_end(source_settings, monkeypatch, tmp_path):
    settings, _ = source_settings
    _env(monkeypatch, settings, tmp_path)
    assert main(["extract"]) == 0
    assert len(list((tmp_path / "raw").glob("crashes_*.csv"))) == 1
    run = json.loads((tmp_path / "logs" / "runs.jsonl").read_text().splitlines()[-1])
    assert run["status"] == "SUCCESS" and run["records_fetched"] == "3"
    log_text = (tmp_path / "logs" / "ingestion.log").read_text()
    assert "PIPELINE SUMMARY" in log_text and "Extraction SUCCESS" in log_text


def test_failure_returns_exit_code_1(source_settings, monkeypatch, tmp_path):
    settings, _ = source_settings
    _env(monkeypatch, settings, tmp_path)
    monkeypatch.setenv("SOURCE_CSV_URL", settings.source_csv_url.replace("rows.csv", "missing.csv"))
    assert main(["extract"]) == 1
    run = json.loads((tmp_path / "logs" / "runs.jsonl").read_text().splitlines()[-1])
    assert run["status"] == "FAILED" and "404" in run["error"]
