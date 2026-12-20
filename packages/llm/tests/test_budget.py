"""Daily spending caps (FR-L8): checked against today's ledger before any model is called."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from typer.testing import CliRunner

from outreel_llm import LLM, BudgetExceeded, LedgerError, LLMError, UsageRecord
from outreel_llm import ledger as ledger_module
from outreel_llm.cli import app
from outreel_llm.ledger import append, read

LIMITS = """
[limits]
daily_usd = 1.0

[limits.tasks]
solo = 0.5
"""

YESTERDAY = "2026-12-17T23:59:59+00:00"
TODAY = date(2026, 12, 18)


class Out(BaseModel):
    ok: bool


class Counter:
    """A `FunctionModel` behaviour that answers ``{"ok": true}`` and counts its calls."""

    def __init__(self) -> None:
        self.calls = 0

    def __call__(self, messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        self.calls += 1
        return ModelResponse(parts=[TextPart('{"ok": true}')])


@pytest.fixture(autouse=True)
def fixed_day(monkeypatch: pytest.MonkeyPatch) -> None:
    """Freezes "today" so ledger rows written below fall on a known UTC day."""
    monkeypatch.setattr(ledger_module, "today", lambda: TODAY)


@pytest.fixture
def capped(config_path: Path) -> Path:
    with config_path.open("a", encoding="utf-8") as f:
        f.write(LIMITS)
    return config_path


@pytest.fixture
def ledger_file(repo: Path) -> Path:
    return repo / "data" / "usage.jsonl"


def spend(path: Path, task: str, cost: float, at: str = "2026-12-18T09:00:00+00:00") -> None:
    append(path, UsageRecord(task=task, model="cheap", provider="alpha", cost_usd=cost, at=at))


def run(config_path: Path, task: str) -> tuple[Counter, Out]:
    counter = Counter()
    llm = LLM.load(config_path, model_override=FunctionModel(counter, model_name="fake"))
    out = llm.generate(task, instructions="i", prompt="p", output_type=Out)
    return counter, out


def test_under_cap_calls_model(capped: Path, ledger_file: Path) -> None:
    spend(ledger_file, "lead_score", 0.5)
    spend(ledger_file, "solo", 0.4)
    spend(ledger_file, "lead_score", 50.0, at=YESTERDAY)
    counter, out = run(capped, "solo")
    assert out == Out(ok=True)
    assert counter.calls == 1


def test_daily_cap_blocks_without_call(capped: Path, ledger_file: Path) -> None:
    spend(ledger_file, "lead_score", 0.6)
    spend(ledger_file, "reply_triage", 0.4)
    counter = Counter()
    llm = LLM.load(capped, model_override=FunctionModel(counter, model_name="fake"))
    with pytest.raises(BudgetExceeded) as exc:
        llm.generate("lead_score", instructions="i", prompt="p", output_type=Out)
    assert counter.calls == 0
    assert isinstance(exc.value, LLMError)
    assert (exc.value.scope, exc.value.task) == ("daily", "lead_score")
    assert exc.value.spent_usd == pytest.approx(1.0)
    assert exc.value.cap_usd == 1.0
    message = str(exc.value)
    assert "Daily spending cap reached: $1.0000 spent today (UTC) of $1.00" in message
    assert "[limits] daily_usd" in message
    assert "\n" not in message
    assert len(read(ledger_file)) == 2  # the refused call is not recorded


def test_task_cap_blocks_only_that_task(capped: Path, ledger_file: Path) -> None:
    spend(ledger_file, "solo", 0.5)
    with pytest.raises(BudgetExceeded, match=r"Daily cap for task 'solo' reached") as exc:
        run(capped, "solo")
    assert exc.value.scope == "task"
    assert "[limits.tasks] solo" in str(exc.value)
    counter, _ = run(capped, "lead_score")
    assert counter.calls == 1


def test_crossing_call_completes_then_next_is_refused(
    capped: Path, ledger_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # The gateway stamps rows with the real time, so count against the real UTC day here.
    monkeypatch.setattr(ledger_module, "today", lambda: datetime.now(UTC).date())
    append(ledger_file, UsageRecord(task="t", model="cheap", cost_usd=0.99))
    counter = Counter()

    def pricey(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        counter(messages, info)
        return ModelResponse(parts=[TextPart('{"ok": true}')], provider_details={"cost": 0.2})

    llm = LLM.load(capped, model_override=FunctionModel(pricey, model_name="fake"))
    llm.generate("t", instructions="i", prompt="p", output_type=Out)
    with pytest.raises(BudgetExceeded, match=r"\$1\.1900 spent today"):
        llm.generate("t", instructions="i", prompt="p", output_type=Out)
    assert counter.calls == 1
    assert [r.cost_usd for r in read(ledger_file)] == [0.99, 0.2]


def test_no_limits_never_reads_ledger(
    config_path: Path, ledger_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    spend(ledger_file, "t", 1000.0)

    def boom(path: Path) -> list[UsageRecord]:
        raise AssertionError("ledger read without limits")

    monkeypatch.setattr(ledger_module, "read", boom)
    counter, _ = run(config_path, "t")
    assert counter.calls == 1


runner = CliRunner()


def test_usage_today_shows_totals_and_caps(
    capped: Path, ledger_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OUTREEL_LLM_CONFIG", str(capped))
    spend(ledger_file, "solo", 0.5)
    spend(ledger_file, "lead_score", 0.25)
    spend(ledger_file, "lead_score", 7.0, at=YESTERDAY)
    result = runner.invoke(app, ["usage", "--today"])
    assert result.exit_code == 0, result.output
    lines = result.output.splitlines()
    assert lines[0] == "Today (2026-12-18 UTC)"
    assert lines[2].split() == ["solo", "1", "0", "0", "0.5000"]
    assert lines[3].split() == ["lead_score", "1", "0", "0", "0.2500"]
    assert lines[4].split() == ["total", "2", "0.7500"]
    assert "Caps (UTC day):" in lines
    assert "daily                $0.7500 of $1.00 ($0.2500 left)" in result.output
    words = [line.split() for line in lines]
    assert ["task", "solo", "$0.5000", "of", "$0.50", "(reached)"] in words


def test_usage_today_empty_without_caps(ledger_file: Path, config_path: Path) -> None:
    spend(ledger_file, "t", 3.0, at=YESTERDAY)
    result = runner.invoke(app, ["usage", "--today"], env={"OUTREEL_LLM_CONFIG": str(config_path)})
    assert result.exit_code == 0, result.output
    assert result.output.splitlines() == [
        "Today (2026-12-18 UTC)",
        "No usage recorded today.",
        "",
        "No spending cap set ([limits] in config/llm.toml).",
    ]


def test_usage_today_json_includes_caps(
    capped: Path, ledger_file: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OUTREEL_LLM_CONFIG", str(capped))
    spend(ledger_file, "solo", 0.5)
    spend(ledger_file, "lead_score", 7.0, at=YESTERDAY)
    result = runner.invoke(app, ["usage", "--today", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.stdout)
    assert data["day"] == "2026-12-18"
    assert data["since"] is None
    assert data["total"]["cost_usd"] == 0.5
    assert data["caps"] == [
        {"name": "daily", "cap_usd": 1.0, "spent_usd": 0.5, "left_usd": 0.5, "reached": False},
        {
            "name": "task solo",
            "cap_usd": 0.5,
            "spent_usd": 0.5,
            "left_usd": 0.0,
            "reached": True,
        },
    ]


def test_usage_today_json_without_caps(ledger_file: Path, config_path: Path) -> None:
    result = runner.invoke(
        app, ["usage", "--today", "--json"], env={"OUTREEL_LLM_CONFIG": str(config_path)}
    )
    assert result.exit_code == 0, result.output
    assert json.loads(result.stdout)["caps"] == []


def test_damaged_ledger_blocks_capped_call(capped: Path, ledger_file: Path) -> None:
    spend(ledger_file, "solo", 0.1)
    with ledger_file.open("a", encoding="utf-8") as f:
        f.write("garbage\n")
    spend(ledger_file, "solo", 0.1)
    counter = Counter()
    llm = LLM.load(capped, model_override=FunctionModel(counter, model_name="fake"))
    with pytest.raises(LedgerError, match=r"line 2 is not a valid record"):
        llm.generate("solo", instructions="i", prompt="p", output_type=Out)
    assert counter.calls == 0


def test_usage_damaged_ledger_exits_with_one_line(ledger_file: Path, config_path: Path) -> None:
    spend(ledger_file, "t", 0.1)
    with ledger_file.open("a", encoding="utf-8") as f:
        f.write("{broken\n")
    spend(ledger_file, "t", 0.1)
    result = runner.invoke(app, ["usage", "--json"], env={"OUTREEL_LLM_CONFIG": str(config_path)})
    assert result.exit_code == 1
    assert result.stdout == ""
    lines = result.stderr.splitlines()
    assert len(lines) == 1
    assert lines[0].startswith(f"Ledger {ledger_file} line 2 is not a valid record: ")
    assert "Traceback" not in result.output
