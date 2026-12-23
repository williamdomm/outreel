"""``outreel-agent backup``: a consistent, checked copy that never replaces the live store."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pytest
from typer.testing import CliRunner, Result

from outreel_agent import cli
from outreel_agent.backup import BackupError, back_up
from outreel_agent.leads import LeadInput, LeadState
from outreel_agent.store import LeadStore, StoreBusyError

runner = CliRunner()


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


@pytest.fixture
def db(tmp_path: Path) -> Path:
    path = tmp_path / "data #1" / "agent.db"
    with LeadStore(path) as store:
        store.add_many(LeadInput(name=f"Shop {n}", website=f"s{n}.example") for n in range(3))
        store.transition(1, LeadState.SKIPPED, "no products")
        store.suppress("stop@other.example")
    return path


def _run(db: Path, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(db), "backup", *args])


def _dump(path: Path) -> list[str]:
    connection = sqlite3.connect(path)
    try:
        return list(connection.iterdump())
    finally:
        connection.close()


def test_copy_holds_everything_and_works_as_a_store(db: Path, tmp_path: Path) -> None:
    db.chmod(0o600)
    before = db.read_bytes()
    target = tmp_path / "copy.db"
    result = _run(db, str(target))
    assert result.exit_code == 0, result.output
    assert result.stdout == f"Backed up 3 leads to {target}\n"
    assert _dump(target) == _dump(db)
    assert db.read_bytes() == before
    assert target.stat().st_mode & 0o777 == 0o600
    assert sorted(path.name for path in tmp_path.iterdir()) == ["copy.db", "cwd", "data #1"]
    with LeadStore(target) as store:
        assert store.history(1)[-1].note == "no products"
        assert store.suppressions().emails == {"stop@other.example"}


def test_existing_file_needs_force(db: Path, tmp_path: Path) -> None:
    target = tmp_path / "copy.db"
    target.write_text("mine", encoding="utf-8")
    refused = _run(db, str(target))
    assert refused.exit_code == 1
    assert refused.stderr == f"{target} already exists; use --force to replace it.\n"
    assert target.read_text(encoding="utf-8") == "mine"
    assert _run(db, "--force", str(target)).exit_code == 0
    assert _dump(target) == _dump(db)


def test_live_store_is_never_overwritten(db: Path, tmp_path: Path) -> None:
    before = db.read_bytes()
    soft, hard = tmp_path / "soft.db", tmp_path / "hard.db"
    soft.symlink_to(db)
    hard.hardlink_to(db)
    around = db.parent / ".." / db.parent.name / db.name
    side = db.with_name("agent.db-journal")
    for target in (db, soft, hard, around, side):
        result = _run(db, "--force", str(target))
        assert result.exit_code == 1, target
        assert "belongs to the lead store itself" in result.stderr
    assert db.read_bytes() == before
    assert soft.is_symlink()
    assert not side.exists()


def test_uncommitted_changes_are_left_out(db: Path, tmp_path: Path) -> None:
    before = _dump(db)
    writer = sqlite3.connect(db, isolation_level=None)
    try:
        writer.execute("BEGIN IMMEDIATE")
        writer.execute("UPDATE leads SET name = 'half done'")
        assert back_up(db, tmp_path / "copy.db", busy_timeout=0.1) == 3
        writer.execute("COMMIT")
        writer.execute("BEGIN EXCLUSIVE")
        with pytest.raises(StoreBusyError, match="is busy"):
            back_up(db, tmp_path / "second.db", busy_timeout=0.1)
        writer.execute("ROLLBACK")
    finally:
        writer.close()
    assert _dump(tmp_path / "copy.db") == before
    assert not (tmp_path / "second.db").exists()


def test_damaged_store_keeps_the_last_good_backup(db: Path, tmp_path: Path) -> None:
    target = tmp_path / "copy.db"
    back_up(db, target)
    good = target.read_bytes()
    data = bytearray(db.read_bytes())
    data[4096:] = b"\xff" * (len(data) - 4096)  # every page after the first
    db.write_bytes(data)
    with pytest.raises(BackupError):
        back_up(db, target, force=True)
    assert target.read_bytes() == good
    assert sorted(path.name for path in tmp_path.iterdir()) == ["copy.db", "cwd", "data #1"]


def test_errors_are_one_line(db: Path, tmp_path: Path) -> None:
    missing = tmp_path / "no" / "agent.db"
    result = _run(missing, str(tmp_path / "copy.db"))
    assert result.stderr == f"There is no lead store at {missing}.\n"
    assert not missing.parent.exists()

    result = _run(db, str(tmp_path / "no" / "copy.db"))
    assert result.exit_code == 1
    assert result.stderr.startswith("Cannot write ")

    text = tmp_path / "notes.db"
    text.write_text("not a database, but long enough to look at " * 20, encoding="utf-8")
    assert "file is not a database" in _run(text, str(tmp_path / "copy.db")).stderr
    other = tmp_path / "other.db"
    sqlite3.connect(other).execute("CREATE TABLE t (x)").connection.close()
    assert "is not a lead store" in _run(other, str(tmp_path / "copy.db")).stderr
    assert not (tmp_path / "copy.db").exists()


def test_older_store_is_copied_without_upgrading_it(tmp_path: Path) -> None:
    path = tmp_path / "agent.db"
    old = sqlite3.connect(path)
    old.executescript((Path(__file__).parent / "agent_0_4_0.sql").read_text(encoding="utf-8"))
    old.close()
    before = path.read_bytes()
    assert back_up(path, tmp_path / "copy.db") == 2
    assert path.read_bytes() == before
    assert "enrichments" not in " ".join(_dump(tmp_path / "copy.db"))
    with LeadStore(tmp_path / "copy.db") as store:
        assert len(store.leads()) == 2
