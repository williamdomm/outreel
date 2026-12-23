"""``outreel-agent todo``: every kind of step, its commands, and that nothing changes."""

from __future__ import annotations

import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent import store as store_module
from outreel_agent.leads import LeadInput, LeadState, SiteData
from outreel_agent.store import LeadStore
from outreel_agent.todo import TodoKind, todo

runner = CliRunner()
NOW = datetime.now(UTC).replace(tzinfo=None)


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


def _run(store: LeadStore, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(store.path), "todo", *args])


def _add(store: LeadStore, name: str, *, email: bool = True) -> int:
    website = f"{name.lower()}.example"
    address = f"info@{website}" if email else None
    [lead] = store.add_many([LeadInput(name=name, website=website, email=address)])
    return lead.id


def _drafted(store: LeadStore, name: str, *, email: bool = True) -> int:
    return store.add_draft(_add(store, name, email=email), subject="Hi", body="Body").id


def _approved(store: LeadStore, name: str, *, email: bool = True) -> int:
    return store.approve_draft(_drafted(store, name, email=email)).lead_id


def _qualified(store: LeadStore, name: str) -> int:
    lead_id = _add(store, name)
    store.enrich(lead_id, SiteData(url=f"https://{name.lower()}.example/"))
    store.transition(lead_id, LeadState.QUALIFIED)
    return lead_id


@pytest.fixture
def busy(store: LeadStore, monkeypatch: pytest.MonkeyPatch) -> LeadStore:
    """Leads in every state that needs the operator, and some that do not."""
    for name, days in (("Old", 7), ("Recent", 6)):
        monkeypatch.setattr(store_module, "_utcnow", lambda days=days: NOW - timedelta(days=days))
        store.mark_sent(_approved(store, name), cap=9)
    monkeypatch.undo()
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)
    _drafted(store, "Drafted")  # lead 3
    script = store.path.parent / "demos" / "scripted.example" / "script.json"
    script.parent.mkdir(parents=True)
    script.write_text("{}", encoding="utf-8")
    _qualified(store, "Scripted")  # 4
    _qualified(store, "Unscripted")  # 5
    video = store.path.parent / "video.mp4"
    video.write_bytes(b"0")
    store.save_demo(_qualified(store, "Demoed"), product="Mug", video_path=str(video))  # 6
    _approved(store, "Approved")  # 7
    _approved(store, "Nomail", email=False)  # 8
    answered = _approved(store, "Answered")  # 9
    store.mark_sent(answered, cap=9)
    store.transition(answered, LeadState.REPLIED)
    _add(store, "Untouched")  # 10
    return store


def test_steps_and_their_commands(busy: LeadStore) -> None:
    steps = todo(busy, follow_up_days=7, now=NOW)
    assert [(step.kind, step.lead.name, step.commands) for step in steps] == [
        (TodoKind.REPLY, "Answered", ("triage 9 -", "won 9", "lost 9")),
        (TodoKind.SEND, "Approved", ("export data/outbox", "mark-sent 7")),
        (TodoKind.SEND, "Nomail", ("leads set-email 8 ADDRESS", "mark-sent 8")),
        (TodoKind.DRAFT, "Drafted", ("review", "approve 3", "edit 3", "reject 3")),
        (TodoKind.DEMO, "Scripted", ("demo 4 --render",)),
        (TodoKind.DEMO, "Demoed", ("draft 6",)),
        (TodoKind.FOLLOW_UP, "Old", ("mark-replied 1", "lost 1")),
    ]
    assert steps[-1].why == "sent 7 days ago"
    assert len(todo(busy, follow_up_days=6, now=NOW)) == 8
    assert len(todo(busy, follow_up_days=8, now=NOW)) == 6


def test_command_only_reads(busy: LeadStore) -> None:
    def contents() -> tuple[list[str], set[Path]]:
        with sqlite3.connect(busy.path) as db:
            dump = list(db.iterdump())
        db.close()
        return dump, set(busy.path.parent.rglob("*"))

    before = contents()
    result = _run(busy, "--follow-up-days", "6")
    assert result.exit_code == 0, result.output
    assert contents() == before
    lines = result.stdout.splitlines()
    assert lines[:3] == [
        "Replies to answer (1)",
        "  Lead 9 (Answered): replied today",
        f"    outreel-agent --db {busy.path} triage 9 -",
    ]
    assert "Sent, no reply yet (2)" in lines
    assert lines[-1] == "8 leads waiting for you."


def test_printed_commands_exist(busy: LeadStore) -> None:
    """Every command printed is one the command line knows, with the options it has."""
    commands = {
        command for step in todo(busy, follow_up_days=1, now=NOW) for command in step.commands
    }
    for command in commands:
        result = runner.invoke(cli.app, [*command.split(), "--help"])
        assert result.exit_code == 0, command


def test_suppressed_leads_are_only_to_be_stopped(store: LeadStore) -> None:
    _drafted(store, "Drafted")
    _approved(store, "Approved")
    store.save_demo(_qualified(store, "Demoed"), product="Mug", video_path="gone.mp4")
    for value in ("drafted.example", "info@approved.example", "demoed.example"):
        store.suppress(value)  # as 0.4.0 did, without moving approved leads
    steps = todo(store, follow_up_days=7, now=NOW)
    assert [(step.kind, step.commands) for step in steps] == [
        (TodoKind.STOP, ("reject 1",)),
        (TodoKind.STOP, ("unsubscribe info@approved.example",)),
    ]
    store.unsubscribe("info@approved.example")
    assert len(todo(store, follow_up_days=7, now=NOW)) == 1


def test_missing_demo_video_is_rendered_again(store: LeadStore) -> None:
    store.save_demo(_qualified(store, "Demoed"), product="Mug", video_path="gone.mp4")
    [step] = todo(store, follow_up_days=7, now=NOW)
    assert step.why == "the video is missing: gone.mp4"
    assert step.commands == ("demo 1 --render",)


def test_nothing_to_do_and_default_store(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    assert runner.invoke(cli.app, ["todo"]).stdout == "Nothing to do.\n"
    assert runner.invoke(cli.app, ["todo", "--follow-up-days", "0"]).exit_code == 2
    path = tmp_path / "env.db"
    with LeadStore(path) as store:
        _drafted(store, "Drafted")
    monkeypatch.setenv("OUTREEL_AGENT_DB", str(path))
    out = runner.invoke(cli.app, ["todo"]).stdout
    assert "    outreel-agent approve 1\n" in out
    assert out.endswith("1 lead waiting for you.\n")
