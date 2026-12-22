"""``outreel-agent qualify``: each rule, the order of decisions and the dry run."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent.leads import LeadInput, LeadState, SiteData
from outreel_agent.qualify import parse_niches
from outreel_agent.store import LeadStore

runner = CliRunner()


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    """Leads 1-6 enriched, lead 7 new."""
    path = tmp_path / "agent.db"
    rows = [
        ("Good", "good.example", "info@good.example", "Skin  Care"),
        ("No mail", "nomail.example", None, "skin care"),
        ("Tools", "tools.example", "info@tools.example", "tools"),
        ("No niche", "noniche.example", "info@noniche.example", None),
        ("Twin", "twin.example", "INFO@good.example", "skin care"),
        ("Sub", "shop.good.example", "info@shop.good.example", "skin care"),
        ("New", "new.example", "info@new.example", "skin care"),
    ]
    with LeadStore(path) as store:
        store.add_many(LeadInput(name=n, website=w, email=e, niche=k) for n, w, e, k in rows)
        for lead_id in range(1, 7):
            store.enrich(lead_id, SiteData(url="https://x.example/"))
    return path


def _run(db: Path, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(db), "qualify", *args])


def test_rules_and_reasons(db: Path) -> None:
    result = _run(db, "--niche", "skin care, pets")
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [
        "Lead 1 (Good) qualified",
        "Lead 2 (No mail) skipped: no contact email",
        "Lead 3 (Tools) skipped: niche 'tools' not allowed",
        "Lead 4 (No niche) skipped: niche unknown",
        "Lead 5 (Twin) skipped: same business as lead 1 (qualified)",
        "Lead 6 (Sub) skipped: same business as lead 1 (qualified)",
        "Qualified 1, skipped 5.",
    ]
    with LeadStore(db) as store:
        assert store.get(1).state is LeadState.QUALIFIED
        assert store.history(1)[-1].note == "rules passed"
        assert store.get(3).state is LeadState.SKIPPED
        assert store.history(3)[-1].note == "rules: niche 'tools' not allowed"
        assert store.get(7).state is LeadState.NEW


def test_dry_run_decides_the_same_and_changes_nothing(db: Path) -> None:
    dry = _run(db, "--niche", "skin care", "--dry-run")
    assert dry.stdout.endswith("Qualified 1, skipped 5. Dry run: nothing was changed.\n")
    with LeadStore(db) as store:
        assert {store.get(i).state for i in range(1, 7)} == {LeadState.ENRICHED}
        assert len(store.history(1)) == 2
    assert _run(db, "--niche", "skin care").stdout.splitlines()[:-1] == dry.stdout.splitlines()[:-1]


def test_niches_come_from_the_environment_and_default_to_any(
    db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert "Qualified 3, skipped 3." in _run(db, "--dry-run").stdout
    monkeypatch.setenv("OUTREEL_ALLOWED_NICHES", "tools")
    result = _run(db, "--dry-run")
    assert "Lead 3 (Tools) qualified" in result.stdout
    assert "Qualified 1, skipped 5." in result.stdout


def test_suppressed_and_contacted_leads_are_skipped(db: Path) -> None:
    with LeadStore(db) as store:
        store.suppress("tools.example")
        # Lead 8 shares its mailbox with lead 4 and was contacted.
        store.add_many([LeadInput(name="Old", website="old.example", email="info@noniche.example")])
        draft = store.add_draft(8, subject="s", body="b")
        store.approve_draft(draft.id)
        store.transition(8, LeadState.SENT)
    lines = _run(db).stdout.splitlines()
    assert "Lead 3 (Tools) skipped: tools.example is on the suppression list" in lines
    assert "Lead 4 (No niche) skipped: already contacted as lead 8 (sent)" in lines


def test_blank_niche_is_a_usage_error(db: Path) -> None:
    assert _run(db, "--niche", " , ").exit_code == 2


def test_nothing_enriched(tmp_path: Path) -> None:
    assert _run(tmp_path / "empty.db").stdout == "Qualified 0, skipped 0.\n"


def test_parse_niches() -> None:
    assert parse_niches(["Skin  Care, pets", "", "PETS"]) == {"skin care", "pets"}
