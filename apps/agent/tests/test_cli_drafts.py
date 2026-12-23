"""``outreel-agent draft | review | approve | reject | edit`` with a fake LLM and editor."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path

import click
import pytest
from pydantic_ai.messages import ModelMessage
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent.drafts import (
    SENDER_PREFIX,
    UNSUBSCRIBE_PLACEHOLDER,
    Message,
    Sender,
    draft_intro,
)
from outreel_agent.leads import LeadInput, LeadState, SiteData, SiteProduct
from outreel_agent.store import DraftStatus, LeadRecord, LeadStore
from outreel_llm import LLM, NoProviderAvailable

runner = CliRunner()


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keeps the CLI from replacing pytest's log handlers."""
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


@pytest.fixture
def sender(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OUTREEL_SENDER_NAME", "Demo Studio")
    monkeypatch.setenv("OUTREEL_SENDER_ADDRESS", "1 Example Street, Exampletown")


@pytest.fixture
def llm_calls(monkeypatch: pytest.MonkeyPatch, make_llm: Callable[..., LLM]) -> list[int]:
    """Serves `draft_intro` with a `FunctionModel`; records the lead id of every call."""
    llm = make_llm()
    calls: list[int] = []

    def fake(
        lead: LeadRecord,
        sender: Sender,
        demo: Path | None = None,
        *,
        site: SiteData | None = None,
    ) -> Message:
        calls.append(lead.id)
        return draft_intro(lead, sender, demo, llm, site=site)

    monkeypatch.setattr(cli, "draft_intro", fake)
    return calls


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "store" / "agent.db"
    with LeadStore(path) as store:
        store.add_many(
            [
                LeadInput(name="Acme Shop", website="acme.example", email="hello@acme.example"),
                LeadInput(name="Bottle Co", website="bottle.example", niche="drinkware"),
            ]
        )
    return path


def _run(db: Path, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(db), *args])


def test_draft_saves_a_pending_draft(
    db: Path, sender: None, llm_calls: list[int], tmp_path: Path
) -> None:
    demo = tmp_path / "demo.mp4"
    demo.write_bytes(b"\x00")
    result = _run(db, "draft", "1", "--demo", str(demo))
    assert result.exit_code == 0, result.output
    assert result.stdout.startswith("Draft 1 for lead 1 (Acme Shop): A short video for Acme Shop")
    assert llm_calls == [1]
    with LeadStore(db) as store:
        (draft,) = store.drafts()
        assert draft.status is DraftStatus.PENDING
        assert draft.demo_path == str(demo.resolve())
        assert "it is attached" in draft.body
        assert "Sent by Demo Studio, 1 Example Street, Exampletown." in draft.body
        assert store.get(1).state is LeadState.DRAFTED


def test_draft_sends_the_stored_website_data(
    db: Path, sender: None, monkeypatch: pytest.MonkeyPatch, make_llm: Callable[..., LLM]
) -> None:
    seen: list[list[ModelMessage]] = []
    llm = make_llm(seen=seen)
    monkeypatch.setattr(LLM, "load", lambda: llm)
    with LeadStore(db) as store:
        products = [SiteProduct(name="Frost Bottle", price="24.99 USD")]
        store.enrich(1, SiteData(url="https://acme.example/", products=products))
        store.transition(1, LeadState.QUALIFIED)
        store.save_demo(1, product="Frost Bottle", video_path=str(db))
    assert _run(db, "draft", "1").exit_code == 0
    assert _run(db, "draft", "2").exit_code == 0  # picked by hand, never enriched
    first, second = (str(messages) for messages in seen)
    assert "- Frost Bottle" in first
    assert "24.99" not in first
    assert "hello@acme.example" not in first
    assert "Listed products" not in second


def test_draft_twice_fails_before_calling_the_llm(
    db: Path, sender: None, llm_calls: list[int]
) -> None:
    assert _run(db, "draft", "1").exit_code == 0
    again = _run(db, "draft", "1")
    assert again.exit_code == 1
    assert "Lead 1 is drafted; only new or demoed leads can be drafted." in again.stderr
    assert llm_calls == [1]


def test_draft_needs_a_sender(db: Path, llm_calls: list[int]) -> None:
    result = _run(db, "draft", "1")
    assert result.exit_code == 1
    assert "OUTREEL_SENDER_NAME" in result.stderr
    assert llm_calls == []


def test_draft_rejects_a_multiline_sender(
    db: Path, monkeypatch: pytest.MonkeyPatch, llm_calls: list[int]
) -> None:
    monkeypatch.setenv("OUTREEL_SENDER_NAME", "Demo Studio")
    monkeypatch.setenv("OUTREEL_SENDER_ADDRESS", "1 Street\nTown")
    result = _run(db, "draft", "1")
    assert result.exit_code == 1
    assert "Invalid sender settings" in result.stderr
    assert llm_calls == []


def test_draft_unknown_lead_exits_1(db: Path, sender: None, llm_calls: list[int]) -> None:
    result = _run(db, "draft", "9")
    assert result.exit_code == 1
    assert "No lead with id 9." in result.stderr


def test_draft_missing_demo_is_usage_error(db: Path, sender: None, tmp_path: Path) -> None:
    result = _run(db, "draft", "1", "--demo", str(tmp_path / "missing.mp4"))
    assert result.exit_code == 2


def test_draft_llm_failure_exits_1_and_keeps_lead(
    db: Path, sender: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_provider(*_args: object, **_kw: object) -> Message:
        raise NoProviderAvailable("No model for 'outreach_message' has an API key.")

    monkeypatch.setattr(cli, "draft_intro", no_provider)
    result = _run(db, "draft", "1")
    assert result.exit_code == 1
    assert "Could not draft: No model for 'outreach_message'" in result.stderr
    with LeadStore(db) as store:
        assert store.get(1).state is LeadState.NEW
        assert store.drafts() == []


def test_draft_without_keys_uses_the_real_gateway_and_fails(
    db: Path, sender: None, tmp_path: Path
) -> None:
    """The real gateway on a copy of the repo config, with no keys, stops before any call."""
    config = tmp_path / "real" / "config" / "llm.toml"
    config.parent.mkdir(parents=True)
    shutil.copy(Path(__file__).resolve().parents[3] / "config" / "llm.toml", config)
    result = runner.invoke(
        cli.app, ["--db", str(db), "draft", "1"], env={"OUTREEL_LLM_CONFIG": str(config)}
    )
    assert result.exit_code == 1
    assert "Could not draft" in result.stderr
    assert "OPENROUTER_API_KEY" in result.stderr
    assert "Traceback" not in result.output
    with LeadStore(db) as store:
        assert store.get(1).state is LeadState.NEW


def test_review_lists_pending_drafts(db: Path, sender: None, llm_calls: list[int]) -> None:
    empty = _run(db, "review")
    assert empty.exit_code == 0
    assert empty.stdout.strip() == "No drafts waiting for review."
    _run(db, "draft", "1")
    _run(db, "draft", "2")
    _run(db, "approve", "2")
    result = _run(db, "review")
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "=== Draft 1 · lead 1 · Acme Shop <hello@acme.example>" in out
    assert "Subject: A short video for Acme Shop" in out
    assert UNSUBSCRIBE_PLACEHOLDER in out
    assert "Draft 2" not in out
    last = out.rstrip().splitlines()[-1]
    assert last == "1 draft waiting. Next: outreel-agent approve | edit | reject <id>"


def test_review_marks_leads_without_email(db: Path, sender: None, llm_calls: list[int]) -> None:
    _run(db, "draft", "2")
    out = _run(db, "review").stdout
    assert "Bottle Co (no email: copy by hand)" in out


def test_approve_and_reject(
    db: Path, sender: None, llm_calls: list[int], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("INFO")
    _run(db, "draft", "1")
    _run(db, "draft", "2")
    approved = _run(db, "approve", "1")
    assert approved.exit_code == 0, approved.output
    assert approved.stdout.strip() == "Draft 1 approved; lead 1 is now approved."
    rejected = _run(db, "reject", "2", "--reason", "  wrong niche ")
    assert rejected.exit_code == 0, rejected.output
    assert rejected.stdout.strip() == "Draft 2 rejected; lead 2 will not be contacted."
    assert "Lead 1: drafted -> approved (draft 1 approved)" in caplog.text
    assert "Lead 2: drafted -> rejected (draft 2 rejected: wrong niche)" in caplog.text
    with LeadStore(db) as store:
        assert store.get(1).state is LeadState.APPROVED
        assert store.get(2).state is LeadState.REJECTED
        assert store.get_draft(2).reason == "wrong niche"

    twice = _run(db, "reject", "1")
    assert twice.exit_code == 1
    assert "Draft 1 is approved, not pending." in twice.stderr


def test_decisions_on_unknown_draft_exit_1(db: Path) -> None:
    for command in ("approve", "reject", "edit"):
        result = _run(db, command, "5")
        assert result.exit_code == 1, command
        assert "No draft with id 5." in result.stderr


def _fake_editor(monkeypatch: pytest.MonkeyPatch, edit: Callable[[str], str | None]) -> list[str]:
    opened: list[str] = []

    def fake(text: str, extension: str = ".txt") -> str | None:
        opened.append(text)
        return edit(text)

    monkeypatch.setattr(click, "edit", fake)
    return opened


def test_edit_saves_changes(
    db: Path, sender: None, llm_calls: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(db, "draft", "1")
    opened = _fake_editor(
        monkeypatch, lambda t: t.replace("A short video", "A clip").replace("Hi Acme", "Hello Acme")
    )
    result = _run(db, "edit", "1")
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "Draft 1 saved."
    assert opened[0].startswith("Subject: A short video for Acme Shop\n\nHi Acme Shop team,")
    with LeadStore(db) as store:
        draft = store.get_draft(1)
        assert draft.subject == "A clip for Acme Shop"
        assert draft.body.startswith("Hello Acme Shop team,")
        assert draft.status is DraftStatus.PENDING
        assert store.get(1).state is LeadState.DRAFTED


@pytest.mark.parametrize("edit", [lambda t: None, lambda t: t])
def test_edit_without_changes_keeps_draft(
    db: Path,
    sender: None,
    llm_calls: list[int],
    monkeypatch: pytest.MonkeyPatch,
    edit: Callable[[str], str | None],
) -> None:
    _run(db, "draft", "1")
    with LeadStore(db) as store:
        before = store.get_draft(1)
    _fake_editor(monkeypatch, edit)
    result = _run(db, "edit", "1")
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "No changes; draft 1 kept as it was."
    with LeadStore(db) as store:
        assert store.get_draft(1) == before


@pytest.mark.parametrize(
    ("removed", "error"),
    [(UNSUBSCRIBE_PLACEHOLDER, "unsubscribe placeholder"), (SENDER_PREFIX, "sender line")],
)
def test_edit_must_keep_compliance_lines(
    db: Path,
    sender: None,
    llm_calls: list[int],
    monkeypatch: pytest.MonkeyPatch,
    removed: str,
    error: str,
) -> None:
    _run(db, "draft", "1")
    _fake_editor(monkeypatch, lambda t: t.replace(removed, ""))
    result = _run(db, "edit", "1")
    assert result.exit_code == 1
    assert "Edit not saved:" in result.stderr
    assert error in result.stderr
    with LeadStore(db) as store:
        assert removed in store.get_draft(1).body


def test_edit_decided_draft_exits_1_without_opening_editor(
    db: Path, sender: None, llm_calls: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(db, "draft", "1")
    _run(db, "reject", "1")
    opened = _fake_editor(monkeypatch, lambda t: t)
    result = _run(db, "edit", "1")
    assert result.exit_code == 1
    assert "Draft 1 is rejected, not pending." in result.stderr
    assert opened == []


def test_edit_without_an_editor_exits_1(
    db: Path, sender: None, llm_calls: list[int], monkeypatch: pytest.MonkeyPatch
) -> None:
    _run(db, "draft", "1")

    def broken(text: str, extension: str = ".txt") -> str | None:
        raise click.UsageError("vim: Editing failed")

    monkeypatch.setattr(click, "edit", broken)
    result = _run(db, "edit", "1")
    assert result.exit_code == 1
    assert "Could not open an editor: vim: Editing failed" in result.stderr


def test_help_lists_review_commands() -> None:
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    for command in ("draft", "review", "approve", "reject", "edit", "leads"):
        assert command in result.stdout
