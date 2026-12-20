"""The ``outreel-agent`` command line on a lead store in ``tmp_path``."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from outreel_agent import cli
from outreel_agent.leads import LeadState
from outreel_agent.settings import DEFAULT_DB
from outreel_agent.store import LeadStore


def write_csv(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


runner = CliRunner()

CSV = (
    "name,website,email,niche\n"
    "Acme Shop,https://www.acme.example/,hello@acme.example,skincare\n"
    "Acme again,acme.example,,\n"
    "Broken,localhost,,\n"
    "Bottle Co,bottle.example,,drinkware\n"
)


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Keeps the CLI from replacing pytest's log handlers; records the requested levels."""
    levels: list[str] = []
    monkeypatch.setattr(cli, "configure_logging", levels.append)
    return levels


@pytest.fixture
def db(tmp_path: Path) -> Path:
    return tmp_path / "store" / "agent.db"


def _import(db: Path, tmp_path: Path) -> None:
    result = runner.invoke(
        cli.app, ["--db", str(db), "leads", "import", str(write_csv(tmp_path / "l.csv", CSV))]
    )
    assert result.exit_code == 0, result.output


def test_import_reports_counts(db: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("INFO")
    path = write_csv(tmp_path / "l.csv", CSV)
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "import", str(path)])
    assert result.exit_code == 0, result.output
    assert result.stdout.strip() == "Imported 2, duplicates 1, invalid 1."
    assert "Line 4 invalid: website:" in caplog.text
    assert "Line 3 duplicate: acme.example repeats line 2" in caplog.text
    with LeadStore(db) as store:
        assert store.domains() == {"acme.example", "bottle.example"}

    again = runner.invoke(cli.app, ["--db", str(db), "leads", "import", str(path)])
    assert again.stdout.strip() == "Imported 0, duplicates 3, invalid 1."


def test_import_bad_file_exits_1(db: Path, tmp_path: Path) -> None:
    path = write_csv(tmp_path / "l.csv", "name,email\nShop,a@b.example\n")
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "import", str(path)])
    assert result.exit_code == 1
    assert "no website column" in result.stderr
    assert result.stdout == ""


def test_import_missing_argument_is_usage_error(db: Path) -> None:
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "import"])
    assert result.exit_code == 2


def test_list_prints_a_table(db: Path, tmp_path: Path) -> None:
    _import(db, tmp_path)
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "list"])
    assert result.exit_code == 0, result.output
    assert "acme.example" in result.stdout
    assert "hello@acme.example" in result.stdout
    assert "bottle.example" in result.stdout
    assert result.stdout.rstrip().endswith("2 leads.")


def test_list_filters_by_state(db: Path, tmp_path: Path) -> None:
    _import(db, tmp_path)
    with LeadStore(db) as store:
        store.transition(2, LeadState.SKIPPED, note="no products")
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "list", "--state", "skipped"])
    assert result.exit_code == 0, result.output
    assert "bottle.example" in result.stdout
    assert "acme.example" not in result.stdout
    assert result.stdout.rstrip().endswith("1 lead.")


def test_list_rejects_unknown_state(db: Path) -> None:
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "list", "--state", "bogus"])
    assert result.exit_code == 2


def test_show_prints_lead_and_history(db: Path, tmp_path: Path) -> None:
    _import(db, tmp_path)
    with LeadStore(db) as store:
        store.transition(1, LeadState.ENRICHED, note="site fetched")
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "show", "1"])
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert "Lead 1: Acme Shop" in out
    assert "Domain: acme.example" in out
    assert "State: enriched" in out
    assert "imported from l.csv" in out
    assert "site fetched" in out
    assert out.index("imported from l.csv") < out.index("site fetched")


def test_list_and_show_print_markup_literally(
    db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "250")
    csv = "name,website,niche\nAcme [/],acme.example,[bold]tea\n"
    imported = runner.invoke(
        cli.app, ["--db", str(db), "leads", "import", str(write_csv(tmp_path / "l.csv", csv))]
    )
    assert imported.exit_code == 0, imported.output
    with LeadStore(db) as store:
        draft = store.add_draft(1, subject="Hi", body="Hello", demo_path=None)
        store.reject_draft(draft.id, "[red]nope")

    listed = runner.invoke(cli.app, ["--db", str(db), "leads", "list"])
    assert listed.exit_code == 0, listed.output
    assert "Acme [/]" in listed.stdout
    assert "[bold]tea" in listed.stdout

    shown = runner.invoke(cli.app, ["--db", str(db), "leads", "show", "1"])
    assert shown.exit_code == 0, shown.output
    assert "Lead 1: Acme [/]" in shown.stdout
    assert "[red]nope" in shown.stdout


def test_show_unknown_lead_exits_1(db: Path) -> None:
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "show", "7"])
    assert result.exit_code == 1
    assert "No lead with id 7." in result.stderr


def test_db_defaults_to_data_agent_db_in_working_directory() -> None:
    result = runner.invoke(cli.app, ["leads", "list"])
    assert result.exit_code == 0, result.output
    assert (Path.cwd() / DEFAULT_DB).is_file()


def test_db_from_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "env.db"
    monkeypatch.setenv("OUTREEL_AGENT_DB", str(target))
    result = runner.invoke(cli.app, ["leads", "list"])
    assert result.exit_code == 0, result.output
    assert target.is_file()


def test_log_level_option(db: Path, no_log_setup: list[str]) -> None:
    runner.invoke(cli.app, ["-v", "DEBUG", "--db", str(db), "leads", "list"])
    assert no_log_setup == ["DEBUG"]


def test_help_lists_commands() -> None:
    result = runner.invoke(cli.app, ["leads", "--help"])
    assert result.exit_code == 0
    for command in ("import", "list", "show"):
        assert command in result.stdout


def test_unknown_log_level_in_environment(
    monkeypatch: pytest.MonkeyPatch, db: Path, no_log_setup: list[str]
) -> None:
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "loud")
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "list"])
    assert result.exit_code == 1
    assert result.stderr == (
        "OUTREEL_LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL (got 'loud').\n"
    )
    assert "Traceback" not in result.output
    assert no_log_setup == []


def test_unknown_log_level_option(db: Path, no_log_setup: list[str]) -> None:
    result = runner.invoke(cli.app, ["-v", "loud", "--db", str(db), "leads", "list"])
    assert result.exit_code == 2
    assert "loud" in result.output
    assert no_log_setup == []


def test_log_level_option_ignores_case(db: Path, no_log_setup: list[str]) -> None:
    result = runner.invoke(cli.app, ["-v", "debug", "--db", str(db), "leads", "list"])
    assert result.exit_code == 0, result.output
    assert no_log_setup == ["DEBUG"]
