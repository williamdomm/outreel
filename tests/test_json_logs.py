"""``OUTREEL_LOG_FORMAT=json`` works in all three command lines and hides lead contact data."""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from pathlib import Path

import pytest
import typer
from typer.testing import CliRunner

from outreel_agent.cli import app as agent
from outreel_agent.store import LeadStore
from outreel_llm.cli import app as llm
from outreel_studio.cli import app as studio

runner = CliRunner()


@pytest.fixture(autouse=True)
def json_logs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[None]:
    """Asks for JSON logs in an empty folder and puts pytest's log handlers back afterwards."""
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    monkeypatch.setenv("OUTREEL_LOG_FORMAT", "json")
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "DEBUG")
    monkeypatch.delenv("OUTREEL_LLM_CONFIG", raising=False)
    monkeypatch.chdir(tmp_path)
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


def _stderr(app: typer.Typer, *args: str, code: int = 0) -> list[dict[str, str]]:
    result = runner.invoke(app, list(args))
    assert result.exit_code == code, result.output
    lines = [json.loads(line) for line in result.stderr.splitlines()]
    assert all({"time", "level", "logger", "message"} <= set(line) for line in lines)
    return lines


@pytest.mark.parametrize(
    ("app", "args", "logger"),
    [
        (llm, ["check"], "outreel_llm.cli"),
        (studio, ["batch", "."], "outreel_studio.cli"),
        (agent, ["leads", "show", "9"], "outreel_agent.cli"),
    ],
)
def test_errors_are_json_lines(app: typer.Typer, args: list[str], logger: str) -> None:
    last = _stderr(app, *args, code=1)[-1]
    assert (last["level"], last["logger"]) == ("ERROR", logger)
    assert last["message"]


def test_agent_logs_hold_no_contact_data(tmp_path: Path) -> None:
    leads = tmp_path / "leads.csv"
    leads.write_text(
        "name,website,email\n"
        "Acme,acme.example,jane@acme.example\n"
        "Bolt,bolt.example,info@bolt.example\n"
        "Cog,cog.example,not-an-address\n"
        "Dot,Jane Doe,\n",
        encoding="utf-8",
    )
    db = ("--db", str(tmp_path / "agent.db"))
    lines = _stderr(agent, *db, "unsubscribe", "info@bolt.example")
    lines += _stderr(agent, *db, "leads", "import", str(leads))
    with LeadStore(tmp_path / "agent.db") as store:
        store.add_draft(1, subject="Hi", body="Hello", demo_path=None)
    lines += _stderr(agent, *db, "reject", "1", "--reason", "Jane said no, call +1 555 0100")

    messages = [line["message"] for line in lines]
    assert "Line 3 suppressed: [email] is on the suppression list" in messages
    assert "Line 4 invalid" in messages
    assert "Line 5 invalid" in messages
    assert "Lead 1: drafted -> rejected" in messages
    text = json.dumps(lines)
    for private in ("jane", "info@", "not-an-address", "555"):
        assert private not in text.lower()
