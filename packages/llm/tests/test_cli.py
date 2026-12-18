from __future__ import annotations

import re
from pathlib import Path

import pytest
from pydantic_ai.models.test import TestModel
from typer.testing import CliRunner

from outreel_llm import LLM, UsageRecord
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
