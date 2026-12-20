from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from outreel_agent import store as store_module
from outreel_agent.leads import LeadInput, LeadState
from outreel_agent.store import (
    Draft,
    DraftNotFoundError,
    DraftNotPendingError,
    DraftRecord,
    DraftStatus,
    DuplicateLeadError,
    InvalidTransitionError,
    LeadNotFoundError,
    LeadStore,
    StoreBusyError,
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


def test_add_draft_moves_new_lead_to_drafted(store: LeadStore) -> None:
    (lead,) = store.add_many([_lead("a.example")])
    draft = store.add_draft(lead.id, subject="Hi", body="Body\n", demo_path="/v/demo.mp4")
    assert draft.status is DraftStatus.PENDING
    assert draft.demo_path == "/v/demo.mp4"
    assert store.get(lead.id).state is LeadState.DRAFTED
    assert store.history(lead.id)[-1].note == f"draft {draft.id} written"
    assert store.get_draft(draft.id) == draft
    assert store.drafts(DraftStatus.PENDING) == [draft]


def test_add_draft_rejects_a_lead_in_another_state(store: LeadStore) -> None:
    (lead,) = store.add_many([_lead("a.example")])
    store.transition(lead.id, LeadState.SKIPPED)
    with pytest.raises(InvalidTransitionError, match="skipped to drafted"):
        store.add_draft(lead.id, subject="Hi", body="Body")
    assert store.drafts() == []
    with pytest.raises(LeadNotFoundError):
        store.add_draft(99, subject="Hi", body="Body")


def test_approve_and_reject_move_the_lead(
    store: LeadStore, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    a, b = store.add_many([_lead("a.example"), _lead("b.example")])
    first = store.add_draft(a.id, subject="A", body="Body")
    second = store.add_draft(b.id, subject="B", body="Body")

    approved = store.approve_draft(first.id)
    assert approved.status is DraftStatus.APPROVED
    assert store.get(a.id).state is LeadState.APPROVED
    assert store.history(a.id)[-1].note == f"draft {first.id} approved"

    rejected = store.reject_draft(second.id, "too generic")
    assert rejected.status is DraftStatus.REJECTED
    assert rejected.reason == "too generic"
    assert store.get(b.id).state is LeadState.REJECTED
    assert store.history(b.id)[-1].note == f"draft {second.id} rejected: too generic"

    assert store.drafts(DraftStatus.PENDING) == []
    assert [d.id for d in store.drafts()] == [first.id, second.id]
    assert f"Lead {a.id}: drafted -> approved" in caplog.text
    assert f"Lead {b.id}: drafted -> rejected" in caplog.text


def test_decided_drafts_cannot_change(store: LeadStore) -> None:
    (lead,) = store.add_many([_lead("a.example")])
    draft = store.add_draft(lead.id, subject="A", body="Body")
    store.approve_draft(draft.id)
    with pytest.raises(DraftNotPendingError, match="approved, not pending"):
        store.reject_draft(draft.id)
    with pytest.raises(DraftNotPendingError):
        store.approve_draft(draft.id)
    with pytest.raises(DraftNotPendingError):
        store.edit_draft(draft.id, subject="B", body="Other")
    assert store.get(lead.id).state is LeadState.APPROVED


def test_edit_draft_keeps_lead_state(store: LeadStore, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO")
    (lead,) = store.add_many([_lead("a.example")])
    draft = store.add_draft(lead.id, subject="A", body="Body")
    edited = store.edit_draft(draft.id, subject="B", body="New body")
    assert (edited.subject, edited.body, edited.status) == ("B", "New body", DraftStatus.PENDING)
    assert edited.updated_at >= draft.updated_at
    assert store.get(lead.id).state is LeadState.DRAFTED
    assert len(store.history(lead.id)) == 2
    assert f"Draft {draft.id} edited" in caplog.text


def test_unknown_draft(store: LeadStore) -> None:
    with pytest.raises(DraftNotFoundError, match="7"):
        store.get_draft(7)
    for call in (store.approve_draft, store.reject_draft):
        with pytest.raises(DraftNotFoundError):
            call(7)
    with pytest.raises(DraftNotFoundError):
        store.edit_draft(7, subject="S", body="B")


def test_parallel_approve_and_reject_decide_a_draft_once(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "agent.db"
    with LeadStore(path) as setup:
        (lead,) = setup.add_many([_lead("a.example")])
        draft = setup.add_draft(lead.id, subject="A", body="Body")

    read_pending = LeadStore._pending

    def slow_pending(session: Session, draft_id: int) -> Draft:
        # Widen the window between reading the draft and writing the decision.
        row = read_pending(session, draft_id)
        time.sleep(0.3)
        return row

    monkeypatch.setattr(LeadStore, "_pending", staticmethod(slow_pending))
    first, second = LeadStore(path), LeadStore(path)
    start = threading.Barrier(2)
    outcomes: dict[str, DraftRecord | Exception] = {}

    def run(name: str, decide: Callable[[int], DraftRecord]) -> None:
        start.wait()
        try:
            outcomes[name] = decide(draft.id)
        except Exception as exc:
            outcomes[name] = exc

    threads = [
        threading.Thread(target=run, args=("approve", first.approve_draft)),
        threading.Thread(target=run, args=("reject", second.reject_draft)),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    first.close()
    second.close()

    errors = [o for o in outcomes.values() if isinstance(o, Exception)]
    assert len(errors) == 1
    assert isinstance(errors[0], DraftNotPendingError)
    with LeadStore(path) as check:
        decided = check.get_draft(draft.id)
        assert decided.status is not DraftStatus.PENDING
        history = check.history(lead.id)
        assert [h.to_state for h in history] == [
            LeadState.NEW,
            LeadState.DRAFTED,
            LeadState(decided.status.value),
        ]


def test_add_many_rejects_a_domain_added_by_another_store(tmp_path: Path) -> None:
    path = tmp_path / "agent.db"
    with LeadStore(path) as mine, LeadStore(path) as other:
        other.add_many([_lead("a.example")])
        with pytest.raises(DuplicateLeadError, match=r"a\.example"):
            mine.add_many([_lead("b.example"), _lead("a.example")])
        assert mine.domains() == {"a.example"}


def test_add_many_turns_the_unique_index_error_into_duplicate(
    store: LeadStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    store.add_many([_lead("a.example")])
    # A domain check that misses a stored domain leaves it to the unique index.
    monkeypatch.setattr(store_module, "_taken_domains", lambda _session: set())
    with pytest.raises(DuplicateLeadError, match="added meanwhile"):
        store.add_many([_lead("b.example"), _lead("a.example")])
    monkeypatch.undo()
    assert store.domains() == {"a.example"}


def test_a_held_write_lock_raises_store_busy(tmp_path: Path) -> None:
    path = tmp_path / "agent.db"
    with LeadStore(path) as setup:
        (lead,) = setup.add_many([_lead("a.example")])
        draft = setup.add_draft(lead.id, subject="A", body="Body")
    waiting = LeadStore(path, busy_timeout=0.1)
    holder = sqlite3.connect(path, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        with pytest.raises(StoreBusyError, match="is busy"):
            waiting.approve_draft(draft.id)
        with pytest.raises(StoreBusyError, match="is busy"):
            LeadStore(path, busy_timeout=0.1)
        holder.execute("ROLLBACK")
        assert waiting.get_draft(draft.id).status is DraftStatus.PENDING
        assert waiting.approve_draft(draft.id).status is DraftStatus.APPROVED
    finally:
        holder.close()
        waiting.close()
