"""``mark-sent``, ``mark-replied``, ``won``, ``lost`` and the daily send cap."""

from __future__ import annotations

from datetime import timedelta
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent import store as store_module
from outreel_agent.leads import LeadInput, LeadState
from outreel_agent.store import LeadStore, SendCapError

runner = CliRunner()

BODY = "Hi,\n\nSent by Studio, 1 Street.\nTo stop getting emails from me: %UNSUBSCRIBE_URL%\n"


@pytest.fixture(autouse=True)
def setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)
    monkeypatch.setenv("OUTREEL_SENDER_NAME", "Studio")
    monkeypatch.setenv("OUTREEL_SENDER_ADDRESS", "1 Street")
    monkeypatch.setenv("OUTREEL_SENDER_EMAIL", "hi@studio.example")


@pytest.fixture
def approved(store: LeadStore) -> LeadStore:
    """A store with leads 1 to 4 approved and lead 5 new."""
    store.add_many(
        LeadInput(name=f"Shop {n}", website=f"shop{n}.example", email=f"info@shop{n}.example")
        for n in range(1, 6)
    )
    for lead_id in range(1, 5):
        store.approve_draft(store.add_draft(lead_id, subject="Hi", body=BODY).id)
    return store


def _run(store: LeadStore, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(store.path), *args])


def test_outcomes_move_leads_and_keep_notes(approved: LeadStore) -> None:
    result = _run(approved, "mark-sent", "1")
    assert result.exit_code == 0, result.output
    assert result.stdout == "Lead 1 (Shop 1) is now sent.\n"
    assert _run(approved, "mark-replied", "1", "--note", " asked for a call ").exit_code == 0
    assert _run(approved, "won", "1").stdout == "Lead 1 (Shop 1) is now won.\n"
    _run(approved, "mark-sent", "2")
    assert _run(approved, "lost", "2").exit_code == 0
    assert [entry.note for entry in approved.history(1)[-3:]] == [
        "sent by hand",
        "asked for a call",
        None,
    ]
    assert approved.get(2).state is LeadState.LOST


@pytest.mark.parametrize(
    ("command", "lead_id", "message"),
    [
        ("mark-sent", "5", "from new to sent (possible: drafted, enriched, skipped)"),
        ("mark-replied", "1", "from approved to replied (possible: sent, unsubscribed)"),
        ("won", "1", "from approved to won"),
        ("lost", "5", "from new to lost"),
        ("won", "9", "No lead with id 9."),
    ],
)
def test_invalid_moves_are_one_clear_line(
    approved: LeadStore, command: str, lead_id: str, message: str
) -> None:
    result = _run(approved, command, lead_id)
    assert result.exit_code == 1
    assert message in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1


def test_final_state_is_named(approved: LeadStore) -> None:
    for command in ("mark-sent", "lost"):
        _run(approved, command, "1")
    assert "from lost to won (lost is final)." in _run(approved, "won", "1").stderr


def test_suppressed_lead_is_not_marked_sent(approved: LeadStore) -> None:
    approved.suppress("shop1.example")
    assert "it must not be contacted" in _run(approved, "mark-sent", "1").stderr
    assert approved.get(1).state is LeadState.APPROVED


def test_daily_cap(approved: LeadStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OUTREEL_DAILY_SEND_CAP", "2")
    out = tmp_path / "out"
    first = _run(approved, "export", str(out))
    assert first.exit_code == 0, first.output
    assert "Held back 2 approved drafts: the daily cap of 2 allows 2 more today." in first.stdout
    again = _run(approved, "export", str(out))
    assert "Exported 0, already there 2" in again.stdout
    assert len(list(out.iterdir())) == 2

    for lead_id in ("1", "2"):
        assert _run(approved, "mark-sent", lead_id).exit_code == 0
    refused = _run(approved, "mark-sent", "3")
    assert refused.exit_code == 1
    assert "the daily cap of 2 is reached" in refused.stderr
    assert approved.get(3).state is LeadState.APPROVED
    assert len(approved.history(3)) == 3
    blocked = _run(approved, "export", str(out))
    assert blocked.exit_code == 1
    assert "Nothing exported: the daily cap of 2 is reached." in blocked.stderr

    now = store_module._utcnow()
    monkeypatch.setattr(store_module, "_utcnow", lambda: now + timedelta(days=1))
    assert approved.sent_today() == 0
    assert _run(approved, "mark-sent", "3").exit_code == 0


def test_cap_of_zero_pauses_sending(approved: LeadStore) -> None:
    with pytest.raises(SendCapError):
        approved.mark_sent(1, cap=0)


@pytest.mark.parametrize("value", ["-1", "many"])
def test_bad_cap_is_one_line(
    approved: LeadStore, monkeypatch: pytest.MonkeyPatch, value: str
) -> None:
    monkeypatch.setenv("OUTREEL_DAILY_SEND_CAP", value)
    result = _run(approved, "mark-sent", "1")
    assert result.exit_code == 1
    assert result.stderr.startswith("OUTREEL_DAILY_SEND_CAP: ")
    assert len(result.stderr.strip().splitlines()) == 1
