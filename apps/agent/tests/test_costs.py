"""LLM cost per lead: what the agent commands record and what ``show`` and ``stats`` report."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent.costs import LeadCost, cost_by_lead, lead_line, summary_line
from outreel_agent.leads import LeadInput, LeadState, SiteData, SiteProduct
from outreel_agent.store import LeadStore
from outreel_llm import LLM, UsageRecord
from outreel_llm.ledger import append, read

runner = CliRunner()


@pytest.fixture(autouse=True)
def setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)
    monkeypatch.setenv("OUTREEL_SENDER_NAME", "Demo Studio")
    monkeypatch.setenv("OUTREEL_SENDER_ADDRESS", "1 Example Street, Exampletown")


@pytest.fixture
def leads(store: LeadStore) -> LeadStore:
    store.add_many(
        LeadInput(name=f"Shop {n}", website=f"s{n}.example", email=f"info@s{n}.example")
        for n in (1, 2, 3)
    )
    return store


@pytest.fixture
def ledger(make_llm: Callable[..., LLM]) -> Path:
    """The ledger of the copied config, which the command line finds from its folder."""
    path = make_llm().ledger_path
    assert path is not None
    return path


def _run(store: LeadStore, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(store.path), *args])


def _call(usd: float, reference: str | None = None, **changes: Any) -> UsageRecord:
    return UsageRecord(task="t", model="m", cost_usd=usd, reference=reference, **changes)


def test_commands_record_the_lead_and_nothing_personal(
    leads: LeadStore, monkeypatch: pytest.MonkeyPatch, make_llm: Callable[..., LLM], tmp_path: Path
) -> None:
    score = {"score": 80, "reason": "Good photos.", "product": "Mug"}
    reply = {"category": "interested", "summary": "Wants more.", "answer": "Thank you!"}
    intro = {"subject": "Hi", "opening_line": "Hello,", "sentences": ["One.", "Two."]}
    llm = make_llm([score, intro, reply])
    assert llm.ledger_path is not None
    monkeypatch.setattr(LLM, "load", lambda: llm)
    leads.enrich(2, SiteData(url="https://s2.example/", products=[SiteProduct(name="Mug")]))
    leads.transition(2, LeadState.QUALIFIED)
    assert _run(leads, "score", "2").exit_code == 0
    leads.save_demo(2, product="Mug", video_path=str(leads.path))
    assert _run(leads, "draft", "2").exit_code == 0
    leads.approve_draft(1)
    leads.mark_sent(2, cap=1)
    answer = tmp_path / "reply.txt"
    answer.write_text("Sounds nice, tell me more", encoding="utf-8")
    assert _run(leads, "triage", "2", str(answer)).exit_code == 0
    assert [(row.task, row.reference) for row in read(llm.ledger_path)] == [
        ("lead_score", "lead:2"),
        ("outreach_message", "lead:2"),
        ("reply_triage", "lead:2"),
    ]
    text = llm.ledger_path.read_text(encoding="utf-8")
    assert "s2.example" not in text
    assert "Shop" not in text
    shown = _run(leads, "leads", "show", "2").stdout
    assert "LLM cost: $0.00000 in 3 calls (target: at most $0.01 per lead)" in shown


def test_show_and_stats_report_the_cost(leads: LeadStore, ledger: Path) -> None:
    for record in (
        _call(0.004, "lead:1"),
        _call(0.006, "lead:1"),
        _call(0.012, "lead:3"),
        _call(5.0),  # as 0.5.0 wrote it
        _call(5.0, "lead:9"),  # not in this store
        _call(5.0, "lead:1", at="2026-01-01T00:00:00+00:00"),  # an earlier store's lead 1
        _call(5.0, "lead:1", at="soon"),
    ):
        append(ledger, record)
    first, second, third = (_run(leads, "leads", "show", str(n)).stdout for n in (1, 2, 3))
    assert "LLM cost: $0.01000 in 2 calls (target: at most $0.01 per lead)\n" in first
    assert "LLM cost: no calls recorded for this lead\n" in second
    assert "LLM cost: $0.01200 in 1 call (above the target of $0.01 per lead)\n" in third
    line = _run(leads, "stats").stdout.splitlines()[-1]
    assert line == (
        "LLM cost per lead: $0.01100 on average over 2 leads with calls "
        "(target: at most $0.01); highest $0.01200 (lead 3), 1 above the target"
    )


def test_since_keeps_whole_costs_of_recent_leads(leads: LeadStore) -> None:
    now = datetime.now(UTC)
    later = [now + timedelta(days=days) for days in (0, 5)]
    records = [
        _call(0.001, "lead:1", at=later[0].isoformat()),
        _call(0.002, "lead:1", at=later[1].isoformat()),
        _call(0.009, "lead:2", at=later[0].isoformat()),
    ]
    costs = cost_by_lead(records, leads.leads())
    assert summary_line(costs, later[1].date()).startswith("LLM cost per lead: $0.00300 on")
    assert "over 2 leads" in summary_line(costs)
    assert summary_line(costs, (later[1] + timedelta(days=1)).date()).endswith(
        "- (no calls recorded)"
    )


def test_float_noise_is_not_above_the_target() -> None:
    assert not LeadCost(calls=10, usd=sum([0.001] * 10) + 1e-12).above_target
    assert "above" in lead_line(LeadCost(calls=1, usd=0.010001))


def test_without_config_or_with_a_damaged_ledger(
    leads: LeadStore, make_llm: Callable[..., LLM], caplog: pytest.LogCaptureFixture
) -> None:
    path = make_llm().ledger_path
    assert path is not None
    path.parent.mkdir(exist_ok=True)
    path.write_text("broken\n", encoding="utf-8")
    for args in (("leads", "show", "1"), ("stats",)):
        result = _run(leads, *args)
        assert result.exit_code == 0, result.output
        assert "LLM cost" not in result.stdout
    assert "LLM cost not shown: Ledger" in caplog.text
    (path.parent.parent / "config" / "llm.toml").unlink()
    result = _run(leads, "leads", "show", "1")
    assert result.exit_code == 0
    assert "LLM cost" not in result.stdout
