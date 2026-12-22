"""``outreel-agent stats`` and ``leads export``."""

from __future__ import annotations

import csv
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent import store as store_module
from outreel_agent.exporter import COLUMNS, safe_cell
from outreel_agent.importer import import_csv
from outreel_agent.leads import LeadInput, LeadState, SiteData
from outreel_agent.stats import funnel
from outreel_agent.store import LeadStore

runner = CliRunner()


@pytest.fixture(autouse=True)
def setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


def _run(store: LeadStore, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(store.path), *args])


@pytest.fixture
def worked(store: LeadStore, monkeypatch: pytest.MonkeyPatch) -> LeadStore:
    """Leads 1 to 4 sent on 1 December, answered (or not) on the 10th; lead 5 rejected then."""

    def on(day: int) -> None:
        now = datetime(2026, 12, day, 12, tzinfo=UTC).replace(tzinfo=None)
        monkeypatch.setattr(store_module, "_utcnow", lambda: now)

    on(1)
    store.add_many(LeadInput(name=f"Shop {n}", website=f"shop{n}.example") for n in range(1, 7))
    drafts = [store.add_draft(n, subject="Hi", body="Body") for n in range(1, 6)]
    for draft in drafts[:4]:
        store.approve_draft(draft.id)
        store.mark_sent(draft.lead_id, cap=9)
    on(10)
    store.reject_draft(drafts[4].id)
    store.transition(1, LeadState.REPLIED)
    store.transition(1, LeadState.WON)
    store.transition(2, LeadState.REPLIED)
    store.unsubscribe("shop3.example")
    return store


def test_funnel_follows_leads_from_each_state(worked: LeadStore) -> None:
    stats = funnel(worked.histories().values())

    def row(state: LeadState) -> tuple[int, int, int, int, float | None]:
        s = stats[state]
        return s.entered, s.waiting, s.moved_on, s.dropped, s.conversion

    assert list(stats) == list(LeadState)
    assert row(LeadState.NEW) == (6, 1, 5, 0, 5 / 6)
    assert row(LeadState.DRAFTED) == (5, 0, 4, 1, 0.8)
    assert row(LeadState.SENT) == (4, 1, 2, 1, 0.5)
    assert row(LeadState.REPLIED) == (2, 1, 1, 0, 0.5)
    assert stats[LeadState.WON].entered == 1
    assert stats[LeadState.WON].conversion is None
    assert stats[LeadState.DEMOED].conversion is None

    recent = funnel(worked.histories().values(), date(2026, 12, 10))
    assert recent[LeadState.SENT].entered == 0
    assert recent[LeadState.REPLIED].entered == 2
    assert funnel(worked.histories().values(), date(2026, 12, 1)) == stats


def test_stats_command(worked: LeadStore) -> None:
    result = _run(worked, "stats")
    assert result.exit_code == 0, result.output
    assert "83.3%" in result.stdout
    assert result.stdout.splitlines()[-2:] == [
        "Reply rate: 50.0% (2 of 4 sent)",
        "Win rate: 50.0% (1 of 2 replied)",
    ]
    since = _run(worked, "stats", "--since", "2026-12-10").stdout
    assert since.startswith("Since 2026-12-10 (UTC)\n")
    assert "Reply rate: - (0 of 0 sent)" in since
    assert _run(worked, "stats", "--since", "yesterday").exit_code == 2


def test_stats_of_an_empty_store(store: LeadStore) -> None:
    assert "Reply rate: - (0 of 0 sent)" in _run(store, "stats").stdout


def test_leads_export(store: LeadStore, tmp_path: Path) -> None:
    store.add_many(
        [
            LeadInput(name='=HYPERLINK("http://x.example","Hi")', website="a.example"),
            LeadInput(name='Büro, "B"', website="b.example", email="info@b.example", niche="-1+1"),
        ]
    )
    store.enrich(2, SiteData(url="https://b.example/"))
    store.transition(2, LeadState.QUALIFIED)
    store.save_score(2, score=70, reason="r", product="@Mug")
    path = tmp_path / "leads.csv"
    result = _run(store, "leads", "export", str(path))
    assert result.exit_code == 0, result.output
    assert result.stdout == f"Wrote 2 leads to {path}\n"
    assert path.read_bytes().startswith(b"\xef\xbb\xbf")
    with path.open(encoding="utf-8-sig", newline="") as file:
        header, first, second = csv.reader(file)
    assert tuple(header) == COLUMNS
    assert first[1] == '\'=HYPERLINK("http://x.example","Hi")'
    assert second[:9] == [
        "2",
        'Büro, "B"',
        "b.example",
        "b.example",
        "info@b.example",
        "'-1+1",
        "qualified",
        "70",
        "'@Mug",
    ]
    assert [p.name for p in tmp_path.glob("leads.csv*")] == ["leads.csv"]

    again = _run(store, "leads", "export", str(path))
    assert again.exit_code == 1
    assert "already exists; use --force" in again.stderr
    assert _run(store, "leads", "export", "--force", str(path)).exit_code == 0
    with LeadStore(tmp_path / "copy.db") as copy:
        assert len(import_csv(path, copy).imported) == 2


def test_leads_export_to_a_missing_folder(store: LeadStore, tmp_path: Path) -> None:
    result = _run(store, "leads", "export", str(tmp_path / "no" / "leads.csv"))
    assert result.exit_code == 1
    assert result.stderr.startswith("Cannot write ")


@pytest.mark.parametrize("value", ["=1", "+1", "-1", "@a", "\t=1", "\r=1", "  =1", "\uff1d1"])
def test_formula_cells_are_quoted(value: str) -> None:
    assert safe_cell(value) == f"'{value}"


@pytest.mark.parametrize("value", ["", "Acme", "a=1", "info@acme.example", "3-in-1"])
def test_plain_cells_stay(value: str) -> None:
    assert safe_cell(value) == value
