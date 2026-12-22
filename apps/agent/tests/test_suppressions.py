"""The suppression list: store methods, ``unsubscribe``, ``suppressions list`` and refusals."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent.leads import LeadInput, LeadState
from outreel_agent.store import (
    LeadStore,
    SuppressedLeadError,
    SuppressionKind,
    suppression_key,
)

runner = CliRunner()


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keeps the CLI from replacing pytest's log handlers."""
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    """A store with three leads: 1 sent, 2 replied (same email domain), 3 new."""
    path = tmp_path / "store" / "agent.db"
    with LeadStore(path) as store:
        store.add_many(
            [
                LeadInput(name="Acme Shop", website="acme.example", email="hello@acme.example"),
                LeadInput(name="Acme Labs", website="labs-acme.example", email="team@acme.example"),
                LeadInput(name="Bottle Co", website="bottle.example", niche="drinkware"),
            ]
        )
        for lead_id, end in ((1, LeadState.SENT), (2, LeadState.REPLIED)):
            draft = store.add_draft(lead_id, subject="Hi", body="Body")
            store.approve_draft(draft.id)
            store.transition(lead_id, LeadState.SENT)
            if end is LeadState.REPLIED:
                store.transition(lead_id, LeadState.REPLIED)
    return path


def _run(db: Path, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(db), *args])


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("Hello@Acme.Example", (SuppressionKind.EMAIL, "hello@acme.example")),
        ("https://www.Acme.example/about", (SuppressionKind.DOMAIN, "acme.example")),
        ("  shop.example ", (SuppressionKind.DOMAIN, "shop.example")),
    ],
)
def test_suppression_key(value: str, expected: tuple[SuppressionKind, str]) -> None:
    assert suppression_key(value) == expected


@pytest.mark.parametrize("value", ["@acme.example", "hello@", "a b@acme.example", "localhost"])
def test_suppression_key_rejects(value: str) -> None:
    with pytest.raises(ValueError, match=r"not an email address|no valid domain name"):
        suppression_key(value)


def test_suppress_email(store: LeadStore) -> None:
    [lead, other] = store.add_many(
        [
            LeadInput(name="Acme", website="acme.example", email="hello@acme.example"),
            LeadInput(name="Bottle", website="bottle.example", email="info@bottle.example"),
        ]
    )
    entry = store.suppress("HELLO@acme.example", "asked by email")
    assert (entry.kind, entry.value, entry.reason) == (
        SuppressionKind.EMAIL,
        "hello@acme.example",
        "asked by email",
    )
    assert store.is_suppressed(lead)
    assert not store.is_suppressed(other)


def test_suppress_domain_matches_website_and_email_domain(store: LeadStore) -> None:
    [by_site, by_email, other] = store.add_many(
        [
            LeadInput(name="Acme", website="acme.example"),
            LeadInput(name="Labs", website="labs.example", email="team@Acme.example"),
            LeadInput(name="Bottle", website="bottle.example", email="info@bottle.example"),
        ]
    )
    store.suppress("https://www.acme.example/")
    assert store.is_suppressed(by_site)
    assert store.is_suppressed(by_email)
    assert not store.is_suppressed(other)


def test_suppressed_domain_covers_subdomains(store: LeadStore) -> None:
    [shop, mail, parent, lookalike] = store.add_many(
        [
            LeadInput(name="Shop", website="https://shop.acme.example/"),
            LeadInput(name="Mail", website="other.example", email="a@mail.acme.example"),
            LeadInput(name="Parent", website="corp.example"),
            LeadInput(name="Lookalike", website="notacme.example"),
        ]
    )
    store.suppress("acme.example")
    store.suppress("eu.corp.example")
    assert store.is_suppressed(shop)
    assert store.is_suppressed(mail)
    assert not store.is_suppressed(parent)
    assert not store.is_suppressed(lookalike)
    assert store.suppressions().reason(None, "a.b.acme.example") == "acme.example"
    with pytest.raises(SuppressedLeadError, match=r"acme\.example is on the suppression list"):
        store.add_draft(shop.id, subject="Hi", body="Body")


def test_suppress_is_idempotent(store: LeadStore) -> None:
    first = store.suppress("acme.example", "first")
    again = store.suppress("www.ACME.example", "second")
    assert again == first
    assert [entry.value for entry in store.list_suppressions()] == ["acme.example"]


def test_store_refuses_to_draft_or_approve_suppressed(store: LeadStore) -> None:
    [lead] = store.add_many([LeadInput(name="Acme", website="acme.example")])
    draft = store.add_draft(lead.id, subject="Hi", body="Body")
    store.suppress("acme.example")
    with pytest.raises(SuppressedLeadError):
        store.approve_draft(draft.id)
    assert store.get(lead.id).state is LeadState.DRAFTED
    store.reject_draft(draft.id, "unsubscribed")
    [fresh] = store.add_many([LeadInput(name="Shop", website="shop.example")])
    store.suppress("shop.example")
    with pytest.raises(SuppressedLeadError):
        store.add_draft(fresh.id, subject="Hi", body="Body")
    assert store.get(fresh.id).state is LeadState.NEW
    assert store.drafts()[-1].lead_id == lead.id


def test_unsubscribe_domain_moves_sent_and_replied(
    db: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    with LeadStore(db) as store:
        store.add_many([LeadInput(name="Acme New", website="new.example", email="x@acme.example")])
    result = _run(db, "unsubscribe", "acme.example", "--reason", "replied STOP")
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == (
        "Suppressed domain acme.example; 2 leads moved to unsubscribed, "
        "1 other matching left as they are."
    )
    assert "Lead 4 is new; state left as it is" in caplog.text
    with LeadStore(db) as store:
        assert [lead.state for lead in store.leads()] == [
            LeadState.UNSUBSCRIBED,
            LeadState.UNSUBSCRIBED,
            LeadState.NEW,
            LeadState.NEW,
        ]
        last = store.history(2)[-1]
        assert (last.from_state, last.to_state) == (LeadState.REPLIED, LeadState.UNSUBSCRIBED)
        assert last.note == "unsubscribed: acme.example (replied STOP)"


def test_unsubscribe_email_only_moves_that_lead(db: Path) -> None:
    result = _run(db, "unsubscribe", "Team@Acme.example")
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("Suppressed email team@acme.example; 1 lead moved")
    again = _run(db, "unsubscribe", "team@acme.example")
    assert again.exit_code == 0, again.output
    assert again.stdout.startswith("Already suppressed email team@acme.example; 0 leads moved")
    with LeadStore(db) as store:
        assert store.get(1).state is LeadState.SENT
        assert store.get(2).state is LeadState.UNSUBSCRIBED


def test_unsubscribe_moves_approved_lead_out_of_the_send_queue(db: Path) -> None:
    with LeadStore(db) as store:
        [lead] = store.add_many([LeadInput(name="Ready", website="shop.ready.example")])
        store.approve_draft(store.add_draft(lead.id, subject="Hi", body="Body").id)
    result = _run(db, "unsubscribe", "ready.example")
    assert result.exit_code == 0, result.output
    assert "1 lead moved to unsubscribed, 0 other matching" in result.stdout
    with LeadStore(db) as store:
        assert store.get(lead.id).state is LeadState.UNSUBSCRIBED
        last = store.history(lead.id)[-1]
        assert (last.from_state, last.to_state) == (LeadState.APPROVED, LeadState.UNSUBSCRIBED)


def test_unsubscribe_rejects_bad_value(db: Path) -> None:
    result = _run(db, "unsubscribe", "localhost")
    assert result.exit_code == 1
    assert result.stderr.startswith("Not suppressed: 'localhost' has no valid domain name")
    assert "Traceback" not in result.output


def test_suppressions_list_escapes_cells(db: Path) -> None:
    _run(db, "unsubscribe", "bottle.example", "--reason", "[red]asked")
    _run(db, "unsubscribe", "hello@acme.example")
    result = _run(db, "suppressions", "list")
    assert result.exit_code == 0, result.output
    assert "bottle.example" in result.stdout
    assert "[red]asked" in result.stdout
    assert "hello@acme.example" in result.stdout
    assert result.stdout.rstrip().endswith("2 entries.")


def test_draft_refuses_suppressed_lead(db: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OUTREEL_SENDER_NAME", "Demo Studio")
    monkeypatch.setenv("OUTREEL_SENDER_ADDRESS", "1 Example Street, Exampletown")

    def no_llm(*_args: object) -> None:
        raise AssertionError("the LLM must not be called for a suppressed lead")

    monkeypatch.setattr(cli, "draft_intro", no_llm)
    _run(db, "unsubscribe", "bottle.example")
    result = _run(db, "draft", "3")
    assert result.exit_code == 1
    assert result.stderr.strip() == (
        "Lead 3 is suppressed (bottle.example is on the suppression list); "
        "it must not be contacted."
    )


def test_approve_refuses_suppressed_lead(tmp_path: Path) -> None:
    path = tmp_path / "agent.db"
    with LeadStore(path) as store:
        [lead] = store.add_many([LeadInput(name="Acme", website="acme.example")])
        draft = store.add_draft(lead.id, subject="Hi", body="Body")
        store.suppress("acme.example")
    result = _run(path, "approve", str(draft.id))
    assert result.exit_code == 1
    assert "is on the suppression list" in result.stderr
    assert len(result.stderr.strip().splitlines()) == 1
    with LeadStore(path) as store:
        assert store.get(lead.id).state is LeadState.DRAFTED


def test_import_skips_suppressed_rows(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO")
    path = tmp_path / "agent.db"
    with LeadStore(path) as store:
        store.suppress("acme.example")
        store.suppress("info@bottle.example")
    csv_file = tmp_path / "leads.csv"
    csv_file.write_text(
        "name,website,email\n"
        "Acme,https://acme.example,\n"
        "Labs,labs.example,team@acme.example\n"
        "Bottle,bottle.example,INFO@bottle.example\n"
        "Cup,cup.example,hi@cup.example\n",
        encoding="utf-8",
    )
    result = _run(path, "leads", "import", str(csv_file))
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "Imported 1, duplicates 0, suppressed 3, invalid 0."
    assert "Line 2 suppressed: acme.example is on the suppression list" in caplog.text
    with LeadStore(path) as store:
        assert [lead.domain for lead in store.leads()] == ["cup.example"]


def test_entries_stored_by_older_versions_still_match(tmp_path: Path) -> None:
    """0.5.0 kept Unicode in addresses and stored straße.example as strasse.example."""
    path = tmp_path / "agent.db"
    with LeadStore(path) as store:
        store.suppress("placeholder.example")
        store.suppress("a@placeholder.example")
    with sqlite3.connect(path) as db:
        db.execute("UPDATE suppressions SET value = 'strasse.example' WHERE id = 1")
        db.execute("UPDATE suppressions SET value = 'info@bücher.example' WHERE id = 2")
    db.close()
    with LeadStore(path) as store:
        found = store.suppressions()
        assert found.reason("info@bücher.example", "a.example") == "info@bücher.example"
        assert found.reason("info@xn--bcher-kva.example", "a.example") == "info@bücher.example"
        assert found.reason("hi@bücher.example", "a.example") is None
        assert found.reason(None, "shop.xn--strae-oqa.example") == "strasse.example"
        assert store.suppress("info@bücher.example").id == 2


def test_opt_out_does_not_cover_the_lookalike_domain(store: LeadStore) -> None:
    store.add_many(
        [
            LeadInput(name="A", website="straße.example", email="a@straße.example"),
            LeadInput(name="B", website="strasse.example", email="a@strasse.example"),
        ]
    )
    store.suppress("straße.example")
    store.suppress("a@straße.example")
    assert [store.is_suppressed(lead) for lead in store.leads()] == [True, False]
