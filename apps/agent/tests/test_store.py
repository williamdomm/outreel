from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest

from outreel_agent.leads import LeadInput, LeadState
from outreel_agent.store import (
    DuplicateLeadError,
    InvalidTransitionError,
    LeadNotFoundError,
    LeadStore,
)


def _lead(website: str, name: str = "Shop") -> LeadInput:
    return LeadInput(name=name, website=website)


def test_creates_the_file_and_its_folder(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "data" / "agent.db"
    with LeadStore(path) as store:
        assert store.leads() == []
    assert path.is_file()


def test_add_many_starts_leads_as_new_with_history(store: LeadStore) -> None:
    added = store.add_many([_lead("a.example", "A"), _lead("b.example", "B")], note="from x")
    assert [lead.domain for lead in added] == ["a.example", "b.example"]
    assert all(lead.state is LeadState.NEW for lead in added)
    history = store.history(added[0].id)
    assert len(history) == 1
    assert history[0].from_state is None
    assert history[0].to_state is LeadState.NEW
    assert history[0].note == "from x"
    assert store.domains() == {"a.example", "b.example"}


def test_add_many_rejects_duplicates_atomically(store: LeadStore) -> None:
    store.add_many([_lead("a.example")])
    with pytest.raises(DuplicateLeadError, match=r"a\.example"):
        store.add_many([_lead("c.example"), _lead("https://www.a.example/x")])
    assert store.domains() == {"a.example"}
    with pytest.raises(DuplicateLeadError):
        store.add_many([_lead("d.example"), _lead("d.example")])
    assert store.domains() == {"a.example"}


def test_transition_appends_history(store: LeadStore) -> None:
    (lead,) = store.add_many([_lead("a.example")])
    moved = store.transition(lead.id, LeadState.ENRICHED, note="site fetched")
    assert moved.state is LeadState.ENRICHED
    store.transition(lead.id, LeadState.SKIPPED, note="no contact")
    history = store.history(lead.id)
    assert [(h.from_state, h.to_state) for h in history] == [
        (None, LeadState.NEW),
        (LeadState.NEW, LeadState.ENRICHED),
        (LeadState.ENRICHED, LeadState.SKIPPED),
    ]
    assert history[-1].note == "no contact"
    assert store.get(lead.id).state is LeadState.SKIPPED


def test_transition_rejects_moves_outside_the_pipeline(store: LeadStore) -> None:
    (lead,) = store.add_many([_lead("a.example")])
    with pytest.raises(InvalidTransitionError, match="new to sent"):
        store.transition(lead.id, LeadState.SENT)
    assert store.get(lead.id).state is LeadState.NEW
    assert len(store.history(lead.id)) == 1


def test_unknown_lead(store: LeadStore) -> None:
    for call in (store.get, store.history):
        with pytest.raises(LeadNotFoundError, match="42"):
            call(42)
    with pytest.raises(LeadNotFoundError):
        store.transition(42, LeadState.ENRICHED)


def test_leads_filters_by_state(store: LeadStore) -> None:
    a, b = store.add_many([_lead("a.example"), _lead("b.example")])
    store.transition(b.id, LeadState.SKIPPED)
    assert [lead.id for lead in store.leads()] == [a.id, b.id]
    assert [lead.id for lead in store.leads(LeadState.SKIPPED)] == [b.id]
    assert store.leads(LeadState.WON) == []


def test_history_is_append_only_in_the_database(tmp_path: Path) -> None:
    path = tmp_path / "agent.db"
    with LeadStore(path) as store:
        store.add_many([_lead("a.example")])
    connection = sqlite3.connect(path)
    try:
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("UPDATE state_changes SET note = 'edited'")
        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute("DELETE FROM state_changes")
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE leads SET state = 'bogus'")
    finally:
        connection.close()


def test_reopening_keeps_data(tmp_path: Path) -> None:
    path = tmp_path / "agent.db"
    with LeadStore(path) as store:
        store.add_many([_lead("a.example")])
    with LeadStore(path) as store:
        assert store.domains() == {"a.example"}
