from __future__ import annotations

from pathlib import Path

import pytest

from outreel_llm import LogFormat, LogLevel
from outreel_llm.settings import (
    Settings,
    SettingsError,
    env_files,
    load_settings,
    resolve_api_key,
)


def test_key_from_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_A_KEY", " sk-env ")
    key = resolve_api_key("TEST_A_KEY")
    assert key is not None
    assert key.get_secret_value() == "sk-env"


def test_environment_wins_over_dotenv(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text("TEST_A_KEY=sk-file\n", encoding="utf-8")
    monkeypatch.setenv("TEST_A_KEY", "sk-env")
    key = resolve_api_key("TEST_A_KEY", [dotenv])
    assert key is not None
    assert key.get_secret_value() == "sk-env"


def test_key_from_dotenv_not_exported(tmp_path: Path) -> None:
    import os

    first, second = tmp_path / "a.env", tmp_path / "b.env"
    first.write_text("OTHER=1\n", encoding="utf-8")
    second.write_text("TEST_A_KEY=sk-file\n", encoding="utf-8")
    key = resolve_api_key("TEST_A_KEY", [tmp_path / "missing.env", first, second])
    assert key is not None
    assert key.get_secret_value() == "sk-file"
    assert "TEST_A_KEY" not in os.environ


@pytest.mark.parametrize("blank", ["", "   "])
def test_blank_is_missing(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, blank: str) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"TEST_A_KEY={blank}\n", encoding="utf-8")
    monkeypatch.setenv("TEST_A_KEY", blank)
    assert resolve_api_key("TEST_A_KEY", [dotenv]) is None


def test_secret_repr_hides_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_A_KEY", "sk-very-secret")
    key = resolve_api_key("TEST_A_KEY")
    assert "sk-very-secret" not in repr(key)
    assert "sk-very-secret" not in str(key)


def test_env_files_order(tmp_path: Path) -> None:
    files = env_files(tmp_path)
    assert files == [tmp_path / ".env", Path.cwd() / ".env"]
    assert env_files(None) == [Path.cwd() / ".env"]
    assert env_files(Path.cwd()) == [Path.cwd() / ".env"]


def test_settings_from_env_and_dotenv(monkeypatch: pytest.MonkeyPatch) -> None:
    Path(".env").write_text("OUTREEL_LOG_LEVEL=DEBUG\n", encoding="utf-8")
    monkeypatch.setenv("OUTREEL_LLM_CONFIG", "/x/llm.toml")
    settings = Settings()
    assert settings.llm_config == Path("/x/llm.toml")
    assert settings.log_level == "DEBUG"


def test_log_level_is_parsed_in_any_case(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "warning")
    assert load_settings().log_level is LogLevel.WARNING


def test_unknown_log_level_is_one_line_error(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "loud")
    with pytest.raises(SettingsError) as info:
        load_settings()
    assert str(info.value) == (
        "OUTREEL_LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL (got 'loud')."
    )


def test_log_format(monkeypatch: pytest.MonkeyPatch) -> None:
    assert load_settings().log_format is LogFormat.RICH
    monkeypatch.setenv("OUTREEL_LOG_FORMAT", "JSON")
    assert load_settings().log_format is LogFormat.JSON
    monkeypatch.setenv("OUTREEL_LOG_FORMAT", "xml")
    with pytest.raises(SettingsError) as info:
        load_settings()
    assert str(info.value) == "OUTREEL_LOG_FORMAT must be one of rich, json (got 'xml')."
