from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from outreel_llm import UsageRecord
from outreel_llm.cli import app
from outreel_llm.ledger import append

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
