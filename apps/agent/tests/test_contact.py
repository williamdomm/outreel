"""``leads set-email`` and ``leads reopen``: corrections by hand, and what they never allow."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent.leads import EMAIL_STATES, LeadInput, LeadState, SiteData
from outreel_agent.qualify import qualify
from outreel_agent.stats import funnel
from outreel_agent.store import LeadStore, WrongStateError

runner = CliRunner()


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


@pytest.fixture
def leads(store: LeadStore) -> LeadStore:
    """Lead 1 without an address, lead 2 with one; both new."""
    store.add_many(
        [
            LeadInput(name="Acme", website="acme.example"),
            LeadInput(name="Bolt", website="bolt.example", email="old@bolt.example"),
        ]
    )
    return store


def _run(store: LeadStore, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(store.path), *args])


def _put_in(store: LeadStore, state: LeadState) -> None:
    """Puts lead 2 in a state without walking the pipeline."""
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE leads SET state = ? WHERE id = 2", (state.value,))
    db.close()


def test_set_email_is_kept_in_the_history(leads: LeadStore) -> None:
    result = _run(leads, "leads", "set-email", "1", " info@acme.example ")
    assert result.exit_code == 0, result.output
    assert result.stdout == "Lead 1 (Acme): email is now info@acme.example.\n"
    _run(leads, "leads", "set-email", "2", "shop@bolt.example")
    assert leads.get(1).email == "info@acme.example"
    entry = leads.history(2)[-1]
    assert (entry.from_state, entry.to_state) == (LeadState.NEW, LeadState.NEW)
    assert entry.note == "email set by hand: old@bolt.example -> shop@bolt.example"
    assert "none -> info@acme.example" in (leads.history(1)[-1].note or "")

    again = _run(leads, "leads", "set-email", "2", "shop@bolt.example")
    assert again.exit_code == 0
    assert len(leads.history(2)) == 2


@pytest.mark.parametrize("value", ["", "nobody", "a@b", "a@b.example\nBcc: c@d.example"])
def test_set_email_refuses_a_bad_address(leads: LeadStore, value: str) -> None:
    result = _run(leads, "leads", "set-email", "2", value)
    assert result.exit_code == 1
    assert "is not an email address" in result.stderr
    assert leads.get(2).email == "old@bolt.example"
    assert _run(leads, "leads", "set-email", "9", "a@b.example").exit_code == 1


@pytest.mark.parametrize("listed", ["old@bolt.example", "new@bolt.example", "bolt.example"])
def test_set_email_cannot_get_around_an_opt_out(leads: LeadStore, listed: str) -> None:
    leads.unsubscribe(listed)
    result = _run(leads, "leads", "set-email", "2", "new@bolt.example")
    assert result.exit_code == 1
    assert "it must not be contacted" in result.stderr
    assert leads.get(2).email == "old@bolt.example"
    assert len(leads.history(2)) == 1


@pytest.mark.parametrize("state", list(LeadState))
def test_set_email_only_before_sending(leads: LeadStore, state: LeadState) -> None:
    _put_in(leads, state)
    if state in EMAIL_STATES:
        assert leads.set_email(2, "new@bolt.example").state is state
    else:
        with pytest.raises(WrongStateError, match="before a message was sent"):
            leads.set_email(2, "new@bolt.example")


def _share_address(store: LeadStore, state: LeadState, other: LeadState) -> Result:
    """Gives lead 2, in ``state``, the address of lead 3, in ``other``."""
    store.add_many([LeadInput(name="Cup", website="cup.example", email="info@bücher.example")])
    with sqlite3.connect(store.path) as db:
        db.execute("UPDATE leads SET state = ? WHERE id = 3", (other.value,))
    db.close()
    _put_in(store, state)
    return _run(store, "leads", "set-email", "2", "Info@xn--bcher-kva.example")


@pytest.mark.parametrize(
    ("state", "other"),
    [
        (LeadState.QUALIFIED, LeadState.REJECTED),
        (LeadState.DEMOED, LeadState.SENT),
        (LeadState.DRAFTED, LeadState.LOST),
        (LeadState.APPROVED, LeadState.APPROVED),
    ],
)
def test_set_email_cannot_get_around_the_same_business_rule(
    leads: LeadStore, state: LeadState, other: LeadState
) -> None:
    result = _share_address(leads, state, other)
    assert result.exit_code == 1
    assert f"lead 3 ({other.value}) has the same email address" in result.stderr
    assert leads.get(2).email == "old@bolt.example"
    assert len(leads.history(2)) == 1


@pytest.mark.parametrize(
    ("state", "other", "after_the_rules"),
    [
        (LeadState.ENRICHED, LeadState.REJECTED, LeadState.SKIPPED),
        (LeadState.QUALIFIED, LeadState.SKIPPED, LeadState.QUALIFIED),
    ],
)
def test_set_email_shares_an_address_while_the_rules_still_apply(
    leads: LeadStore, state: LeadState, other: LeadState, after_the_rules: LeadState
) -> None:
    assert _share_address(leads, state, other).exit_code == 0
    leads.qualify(lambda rows, listed: qualify(rows, listed, frozenset()))
    assert leads.get(2).state is after_the_rules


def test_reopened_lead_goes_through_the_rules_again(leads: LeadStore) -> None:
    leads.enrich(1, SiteData(url="https://acme.example/"))
    _run(leads, "qualify")
    assert leads.get(1).state is LeadState.SKIPPED
    refused = _run(leads, "won", "1")
    assert "only `leads reopen` takes a lead out of skipped" in refused.stderr
    _run(leads, "leads", "set-email", "1", "info@acme.example")
    result = _run(leads, "leads", "reopen", "1", "--reason", " address found ")
    assert result.exit_code == 0, result.output
    assert result.stdout == "Lead 1 (Acme) is enriched again.\n"
    entry = leads.history(1)[-1]
    assert (entry.from_state, entry.to_state) == (LeadState.SKIPPED, LeadState.ENRICHED)
    assert entry.note == "reopened: address found"
    [decision] = leads.qualify(lambda rows, listed: qualify(rows, listed, frozenset()))
    assert decision.problems == ()
    assert leads.get(1).state is LeadState.QUALIFIED

    stats = funnel(leads.histories().values())
    enriched = stats[LeadState.ENRICHED]
    assert (enriched.entered, enriched.moved_on, enriched.dropped) == (1, 1, 0)
    assert stats[LeadState.SKIPPED].entered == 1


def test_reopen_a_lead_whose_site_was_refused(leads: LeadStore) -> None:
    leads.transition(2, LeadState.SKIPPED, "not enriched: robots.txt")
    assert leads.reopen(2, "site fixed").state is LeadState.NEW
    leads.enrich(2, SiteData(url="https://bolt.example/"))


@pytest.mark.parametrize("args", [(), ("--reason", "  ")])
def test_reopen_needs_a_reason(leads: LeadStore, args: tuple[str, ...]) -> None:
    leads.transition(2, LeadState.SKIPPED)
    assert _run(leads, "leads", "reopen", "2", *args).exit_code == 2
    assert leads.get(2).state is LeadState.SKIPPED


@pytest.mark.parametrize("listed", ["old@bolt.example", "bolt.example"])
def test_suppressed_lead_is_never_reopened(leads: LeadStore, listed: str) -> None:
    leads.transition(2, LeadState.SKIPPED)
    leads.unsubscribe(listed)
    result = _run(leads, "leads", "reopen", "2", "--reason", "try again")
    assert result.exit_code == 1
    assert "it must not be contacted" in result.stderr
    assert leads.get(2).state is LeadState.SKIPPED


@pytest.mark.parametrize("state", [state for state in LeadState if state is not LeadState.SKIPPED])
def test_only_skipped_leads_are_reopened(leads: LeadStore, state: LeadState) -> None:
    _put_in(leads, state)
    result = _run(leads, "leads", "reopen", "2", "--reason", "please")
    assert result.exit_code == 1
    assert result.stderr == f"Lead 2 is {state.value}; only skipped leads can be reopened.\n"


def test_correct_a_lead_of_an_older_store(tmp_path: Path) -> None:
    path = tmp_path / "agent.db"
    with sqlite3.connect(path) as old:
        old.executescript((Path(__file__).parent / "agent_0_4_0.sql").read_text(encoding="utf-8"))
    old.close()
    with LeadStore(path) as store:
        store.set_email(1, "info@acme.example")
        assert store.get(1).state is LeadState.DRAFTED
        store.transition(2, LeadState.SKIPPED)
        assert store.reopen(2, "mistake").state is LeadState.NEW
        assert [entry.note for entry in store.history(1)][:2] == ["imported", "draft 1 written"]
