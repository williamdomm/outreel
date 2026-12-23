from __future__ import annotations

import importlib.metadata
import json
import logging
import re
from pathlib import Path

import pytest
from pydantic_ai.models.test import TestModel
from rich.logging import RichHandler
from typer.testing import CliRunner

from outreel_llm import LLM, UsageRecord, cli
from outreel_llm.cli import app
from outreel_llm.ledger import append, read

runner = CliRunner()


@pytest.fixture(autouse=True)
def point_at_config(monkeypatch: pytest.MonkeyPatch, config_path: Path) -> None:
    monkeypatch.setenv("OUTREEL_LLM_CONFIG", str(config_path))


def test_help_lists_commands() -> None:
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "check" in result.output
    assert "usage" in result.output


def test_usage_help_lists_choices() -> None:
    result = runner.invoke(app, ["usage", "--help"])
    assert result.exit_code == 0
    assert "task|model|provider" in result.output


def test_check_without_keys() -> None:
    result = runner.invoke(app, ["check"])
    assert result.exit_code == 0, result.output
    assert "alpha        openai    no key (set TEST_A_KEY)" in result.output
    assert "beta         anthropic no key (set TEST_B_KEY)" in result.output
    assert "default            cheap (no key) -> smart (no key)" in result.output
    assert "solo               smart (no key)" in result.output
    assert "Time limit per request: 180 s\n" in result.output


def test_check_shows_the_time_limits(config_path: Path) -> None:
    with config_path.open("a", encoding="utf-8") as f:
        f.write("[timeouts]\nrequest_seconds = 90.5\n[timeouts.tasks]\nsolo = 30\n")
    result = runner.invoke(app, ["check"])
    assert "Time limit per request: 90.5 s, solo 30 s\n" in result.output


def test_check_with_one_key(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_B_KEY", "sk-cli-secret")
    result = runner.invoke(app, ["check"])
    assert result.exit_code == 0
    assert "beta         anthropic ready" in result.output
    assert "cheap (no key) -> smart\n" in result.output
    assert "sk-cli-secret" not in result.output


def test_usage_empty() -> None:
    result = runner.invoke(app, ["usage", "--by", "model"])
    assert result.exit_code == 0
    assert result.output.strip() == "No usage recorded yet."


def test_usage_by_model(repo: Path) -> None:
    ledger = repo / "data" / "usage.jsonl"
    for model, cost in (("cheap", 0.01), ("smart", 0.5), ("cheap", 0.02)):
        append(
            ledger,
            UsageRecord(
                task="t",
                model=model,
                provider="p",
                input_tokens=100,
                output_tokens=10,
                cost_usd=cost,
            ),
        )
    result = runner.invoke(app, ["usage", "--by", "model"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0].split() == ["model", "calls", "in", "tok", "out", "tok", "USD"]
    assert lines[1].split() == ["smart", "1", "100", "10", "0.5000"]
    assert lines[2].split() == ["cheap", "2", "200", "20", "0.0300"]
    assert lines[3].split() == ["total", "3", "0.5300"]


def test_usage_rejects_unknown_field() -> None:
    result = runner.invoke(app, ["usage", "--by", "colour"])
    assert result.exit_code != 0


@pytest.mark.parametrize("command", ["check", "usage"])
def test_missing_config_is_one_line(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, command: str
) -> None:
    path = tmp_path / "absent.toml"
    monkeypatch.setenv("OUTREEL_LLM_CONFIG", str(path))
    result = runner.invoke(app, [command])
    assert result.exit_code == 1
    assert result.stderr == f"Config file {path} does not exist.\n"
    assert result.stdout == ""
    assert isinstance(result.exception, SystemExit)


def test_no_config_found_is_one_line(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OUTREEL_LLM_CONFIG")
    result = runner.invoke(app, ["check"])
    assert result.exit_code == 1
    assert result.stderr.startswith("Could not find config/llm.toml in ")
    assert result.stderr.count("\n") == 1


def test_toml_syntax_error_is_one_line(config_path: Path) -> None:
    config_path.write_text("[routes\n", encoding="utf-8")
    result = runner.invoke(app, ["check"])
    assert result.exit_code == 1
    assert result.stderr.startswith(f"Invalid config file {config_path}: TOML syntax error: ")
    assert "line 1" in result.stderr
    assert result.stderr.count("\n") == 1
    assert "Traceback" not in result.output


def test_invalid_config_is_one_line(config_path: Path) -> None:
    text = config_path.read_text(encoding="utf-8").replace('kind = "openai"', 'kind = "gopher"')
    config_path.write_text(text, encoding="utf-8")
    result = runner.invoke(app, ["usage"])
    assert result.exit_code == 1
    assert result.stderr.startswith(
        f"Invalid config file {config_path}: 1 validation error: providers.alpha.kind: "
    )
    assert result.stderr.count("\n") == 1


@pytest.fixture
def test_model(monkeypatch: pytest.MonkeyPatch) -> None:
    """Makes the CLI's gateway answer every task with Pydantic AI's ``TestModel``."""
    load = LLM.load

    def fake_load(config_path: Path | None = None, **_: object) -> LLM:
        return load(config_path, model_override=TestModel(custom_output_text="pong"))

    monkeypatch.setattr(LLM, "load", fake_load)


@pytest.mark.usefixtures("test_model")
def test_ping_prints_model_latency_tokens_and_cost(repo: Path) -> None:
    result = runner.invoke(app, ["ping"])
    assert result.exit_code == 0, result.output
    assert "Answered by  test (test: test)" in result.stdout
    assert "Latency      " in result.stdout
    assert re.search(r"Tokens       \d+ in, \d+ out", result.stdout)
    assert "Cost         $0.000000" in result.stdout
    assert "Reply        pong" in result.stdout
    records = read(repo / "data" / "usage.jsonl")
    assert [(r.task, r.provider) for r in records] == [("default", "test")]


@pytest.mark.usefixtures("test_model")
def test_ping_named_task_is_recorded_under_it(repo: Path) -> None:
    result = runner.invoke(app, ["ping", "solo"])
    assert result.exit_code == 0, result.output
    assert "No route" not in result.stderr
    assert [r.task for r in read(repo / "data" / "usage.jsonl")] == ["solo"]


@pytest.mark.usefixtures("test_model")
def test_ping_unknown_task_warns_and_uses_default() -> None:
    result = runner.invoke(app, ["ping", "nope"])
    assert result.exit_code == 0, result.output
    assert result.stderr.startswith("No route for 'nope'; using the 'default' route.\n")


def test_ping_without_keys_is_one_error() -> None:
    result = runner.invoke(app, ["ping"])
    assert result.exit_code == 1
    assert result.stderr.startswith("No API key set for any model routed to 'default'.")
    assert result.stdout == ""


def test_ping_help_says_it_is_billed() -> None:
    result = runner.invoke(app, ["ping", "--help"])
    assert result.exit_code == 0
    assert "real, billed call" in result.output


def _write(ledger: Path, *rows: tuple[str, str, float, str]) -> None:
    for task, model, cost, at in rows:
        append(
            ledger,
            UsageRecord(
                task=task,
                model=model,
                provider="p",
                input_tokens=100,
                output_tokens=10,
                cost_usd=cost,
                at=at,
            ),
        )


def test_usage_since_is_inclusive_utc(repo: Path) -> None:
    _write(
        repo / "data" / "usage.jsonl",
        ("old", "cheap", 9.0, "2026-11-30T23:59:59+00:00"),
        # 23:30 at -02:00 is already 1 December in UTC.
        ("edge", "cheap", 0.25, "2026-11-30T23:30:00-02:00"),
        ("new", "smart", 0.5, "2026-12-05T08:00:00+00:00"),
        ("bad", "cheap", 1.0, "yesterday"),
    )
    result = runner.invoke(app, ["usage", "--since", "2026-12-01"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == "Since 2026-12-01 (UTC)"
    assert lines[2].split() == ["new", "1", "100", "10", "0.5000"]
    assert lines[3].split() == ["edge", "1", "100", "10", "0.2500"]
    assert lines[4].split() == ["total", "2", "0.7500"]


def test_usage_since_empty(repo: Path) -> None:
    _write(repo / "data" / "usage.jsonl", ("t", "m", 1.0, "2026-01-01T00:00:00+00:00"))
    result = runner.invoke(app, ["usage", "--since", "2026-02-01"])
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        "Since 2026-02-01 (UTC)",
        "No usage recorded since 2026-02-01.",
    ]


@pytest.mark.parametrize("value", ["2026-13-01", "01/12/2026", "2026-12-01T00:00"])
def test_usage_since_rejects_bad_dates(value: str) -> None:
    result = runner.invoke(app, ["usage", "--since", value])
    assert result.exit_code == 2
    assert "--since" in result.output


def test_usage_since_and_today_conflict() -> None:
    result = runner.invoke(app, ["usage", "--since", "2026-12-01", "--today"])
    assert result.exit_code == 2
    assert "cannot be combined with --today" in result.output


def test_usage_json(repo: Path) -> None:
    _write(
        repo / "data" / "usage.jsonl",
        ("a", "cheap", 0.01, "2026-12-01T00:00:00+00:00"),
        ("b", "smart", 0.5, "2026-12-02T00:00:00+00:00"),
        ("a", "cheap", 0.02, "2026-12-03T00:00:00+00:00"),
    )
    result = runner.invoke(app, ["usage", "--by", "model", "--since", "2026-12-02", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data == {
        "by": "model",
        "since": "2026-12-02",
        "day": None,
        "groups": [
            {"calls": 1, "input_tokens": 100, "output_tokens": 10, "cost_usd": 0.5, "key": "smart"},
            {
                "calls": 1,
                "input_tokens": 100,
                "output_tokens": 10,
                "cost_usd": 0.02,
                "key": "cheap",
            },
        ],
        "total": {"calls": 2, "input_tokens": 200, "output_tokens": 20, "cost_usd": 0.52},
        "caps": None,
    }


def test_usage_json_empty() -> None:
    result = runner.invoke(app, ["usage", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["groups"] == []
    assert data["total"] == {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0.0}


def test_unknown_log_level_in_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "loud")
    result = runner.invoke(app, ["check"])
    assert result.exit_code == 1
    assert result.stderr == (
        "OUTREEL_LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL (got 'loud').\n"
    )
    assert "Traceback" not in result.output


@pytest.fixture
def rich_handler() -> None:
    """Sets up logging beforehand, so the command only changes the level and keeps caplog."""
    logging.getLogger().addHandler(RichHandler())


def _debug_records(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture, args: list[str]
) -> list[logging.LogRecord]:
    load = cli._load

    def logging_load() -> LLM:
        logging.getLogger("outreel_llm.cli").debug("loading the config")
        return load()

    monkeypatch.setattr(cli, "_load", logging_load)
    result = runner.invoke(app, [*args, "check"])
    assert result.exit_code == 0, result.output
    return [r for r in caplog.records if r.levelno == logging.DEBUG]


@pytest.mark.usefixtures("rich_handler")
def test_log_level_option_shows_debug(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("OUTREEL_LOG_LEVEL", raising=False)
    [record] = _debug_records(monkeypatch, caplog, ["-v", "debug"])
    assert record.getMessage() == "loading the config"


@pytest.mark.usefixtures("rich_handler")
def test_no_debug_by_default(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.delenv("OUTREEL_LOG_LEVEL", raising=False)
    assert _debug_records(monkeypatch, caplog, []) == []


@pytest.mark.usefixtures("rich_handler")
def test_log_level_option_beats_environment(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "WARNING")
    assert len(_debug_records(monkeypatch, caplog, ["--log-level", "DEBUG"])) == 1


@pytest.mark.usefixtures("rich_handler")
def test_environment_level_without_option(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "debug")
    assert len(_debug_records(monkeypatch, caplog, [])) == 1


def test_unknown_log_level_option_is_usage_error() -> None:
    result = runner.invoke(app, ["-v", "loud", "check"])
    assert result.exit_code == 2
    assert "loud" in result.output


def test_version_prints_the_installed_version(monkeypatch: pytest.MonkeyPatch) -> None:
    # Eager: works even when settings are invalid, before logging is configured.
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "not-a-level")
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    version = importlib.metadata.version("outreel-llm")
    assert result.output.strip() == f"outreel-llm {version}"
