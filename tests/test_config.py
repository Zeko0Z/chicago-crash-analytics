import pytest

from scripts.config import DEFAULT_CSV_URL, ConfigError, load_settings

ENV_VARS = ("POSTGRES_USER", "POSTGRES_PASSWORD", "POSTGRES_DB", "POSTGRES_PORT", "DB_HOST", "DB_PORT",
            "LOG_LEVEL", "RAW_KEEP_FILES", "SOURCE_CSV_URL", "LOAD_MIN_ROW_RATIO")


@pytest.fixture
def clean_env(monkeypatch, tmp_path):
    for name in ENV_VARS:
        monkeypatch.delenv(name, raising=False)
    return tmp_path / "no.env"  # a .env file that does not exist


def test_missing_credentials_give_clear_error(clean_env):
    with pytest.raises(ConfigError, match="POSTGRES_USER"):
        load_settings(clean_env)


def test_defaults_and_secret_not_printed(clean_env, monkeypatch):
    monkeypatch.setenv("POSTGRES_USER", "u")
    monkeypatch.setenv("POSTGRES_PASSWORD", "very-secret")
    monkeypatch.setenv("POSTGRES_DB", "chicago_crashes")
    monkeypatch.setenv("POSTGRES_PORT", "5433")
    s = load_settings(clean_env)
    assert s.db_host == "localhost"
    assert s.db_port == 5433  # outside Docker: the published port from .env
    assert s.source_csv_url == DEFAULT_CSV_URL
    assert "very-secret" not in repr(s)


def test_docker_values_win(clean_env, monkeypatch):
    for k, v in {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d", "POSTGRES_PORT": "5433",
                 "DB_HOST": "postgres", "DB_PORT": "5432"}.items():
        monkeypatch.setenv(k, v)
    s = load_settings(clean_env)
    assert (s.db_host, s.db_port) == ("postgres", 5432)


@pytest.mark.parametrize("name,value", [("RAW_KEEP_FILES", "abc"), ("LOG_LEVEL", "LOUD"),
                                        ("LOAD_MIN_ROW_RATIO", "2")])
def test_invalid_values_are_rejected(clean_env, monkeypatch, name, value):
    for k, v in {"POSTGRES_USER": "u", "POSTGRES_PASSWORD": "p", "POSTGRES_DB": "d", name: value}.items():
        monkeypatch.setenv(k, v)
    with pytest.raises(ConfigError):
        load_settings(clean_env)
