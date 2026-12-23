"""The ``outreel-agent`` command line on a lead store in ``tmp_path``."""

from __future__ import annotations

import importlib.metadata
import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner

from outreel_agent import cli
from outreel_agent.leads import LeadInput, LeadState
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
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: levels.append(level))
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
    assert result.stdout.strip() == "Imported 2, duplicates 1, suppressed 0, invalid 1."
    assert "Line 4 invalid: website:" in caplog.text
    assert "Line 3 duplicate: acme.example repeats line 2" in caplog.text
    with LeadStore(db) as store:
        assert store.domains() == {"acme.example", "bottle.example"}

    again = runner.invoke(cli.app, ["--db", str(db), "leads", "import", str(path)])
    assert again.stdout.strip() == "Imported 0, duplicates 3, suppressed 0, invalid 1."


def test_import_bad_file_exits_1(db: Path, tmp_path: Path) -> None:
    path = write_csv(tmp_path / "l.csv", "name,email\nShop,a@b.example\n")
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "import", str(path)])
    assert result.exit_code == 1
    assert "no website column" in result.stderr
    assert result.stdout == ""


def test_import_with_mapped_columns(db: Path, tmp_path: Path) -> None:
    path = write_csv(tmp_path / "l.csv", "Shop name,URL,a=b\nAcme,acme.example,tea\n")
    base = ["--db", str(db), "leads", "import", str(path)]
    unknown = runner.invoke(cli.app, [*base, "--map", "name=Shop", "--map", "website=URL"])
    assert unknown.exit_code == 1
    assert "has no 'Shop' column. Its columns are: 'Shop name', 'URL', 'a=b'." in unknown.stderr
    args = [*base, "--map", "name=Shop name", "--map", "Website=url", "--map", "niche=a=b"]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    with LeadStore(db) as store:
        assert (store.get(1).name, store.get(1).niche) == ("Acme", "tea")


@pytest.mark.parametrize(
    "values", [["name"], ["phone=Tel"], ["name="], ["=URL"], ["name=A", "name=B"]]
)
def test_import_refuses_a_bad_mapping(db: Path, tmp_path: Path, values: list[str]) -> None:
    path = write_csv(tmp_path / "l.csv", CSV)
    options = [part for value in values for part in ("--map", value)]
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "import", str(path), *options])
    assert result.exit_code == 2
    assert not db.exists()


def test_import_race_with_another_command_exits_1(
    db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = write_csv(tmp_path / "l.csv", CSV)
    read_domains = LeadStore.domains

    def domains_then_race(self: LeadStore) -> set[str]:
        known = read_domains(self)
        # Another command imports one of the file's domains right after the check.
        with LeadStore(self.path) as other:
            other.add_many([LeadInput(name="Bottle", website="bottle.example")])
        return known

    monkeypatch.setattr(LeadStore, "domains", domains_then_race)
    result = runner.invoke(cli.app, ["--db", str(db), "leads", "import", str(path)])
    assert result.exit_code == 1
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert result.stderr.strip() == (
        "Nothing imported: A lead for bottle.example already exists. "
        "Run the import again to skip leads already stored."
    )
    assert "Traceback" not in result.output
    monkeypatch.undo()
    with LeadStore(db) as store:
        assert store.domains() == {"bottle.example"}


def test_commands_report_a_busy_store(
    db: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _import(db, tmp_path)
    commands = (
        ["leads", "import", str(tmp_path / "l.csv")],
        ["approve", "1"],
        ["reject", "1"],
        ["leads", "list"],
    )
    # Stores opened before the lock is taken fail in the command; the last one on opening.
    opened = [LeadStore(db, busy_timeout=0.05) for _ in commands[:-1]]
    monkeypatch.setattr(
        cli,
        "LeadStore",
        lambda path: opened.pop(0) if opened else LeadStore(path, busy_timeout=0.05),
    )
    holder = sqlite3.connect(db, isolation_level=None)
    try:
        holder.execute("BEGIN IMMEDIATE")
        for args in commands:
            result = runner.invoke(cli.app, ["--db", str(db), *args])
            assert result.exit_code == 1, args
            assert result.stderr.strip() == (
                f"The lead store {db} is busy: another command is writing to it. Try again."
            )
    finally:
        holder.execute("ROLLBACK")
        holder.close()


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


def test_version_prints_the_installed_version(monkeypatch: pytest.MonkeyPatch) -> None:
    # Eager: works even when settings are invalid, before logging is configured.
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "not-a-level")
    result = runner.invoke(cli.app, ["--version"])
    assert result.exit_code == 0
    version = importlib.metadata.version("outreel-agent")
    assert result.output.strip() == f"outreel-agent {version}"
