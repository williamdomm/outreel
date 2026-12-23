"""Copy the lead store to another file with SQLite's online backup API.

The copy is one consistent state of the store, also while other commands use it: a plain file
copy could catch a commit half written. The store is opened as it is, without the upgrade that
`outreel_agent.store.LeadStore` does, so a store can be backed up before a new version touches
it.
"""

from __future__ import annotations

import os
import shutil
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from .store import BUSY_TIMEOUT, StoreBusyError

_SIDE_FILES = ("-journal", "-wal", "-shm")
"""What SQLite appends to the store's name for its own files."""


class BackupError(RuntimeError):
    """The backup was not made; the message says why. An existing file is left as it was."""


def _refuse_live_store(store: Path, target: Path) -> None:
    """Checks that ``target`` is neither the store, by any name, nor one of its side files.

    Raises:
        BackupError: It is.
    """
    live = store.resolve()
    side_files = {live.with_name(live.name + suffix) for suffix in _SIDE_FILES}
    if (target.exists() and target.samefile(store)) or target.resolve() in side_files:
        raise BackupError(f"{target} belongs to the lead store itself; choose another file.")


def _copy(store: Path, target: Path, busy_timeout: float) -> int:
    """Copies ``store`` into the empty file ``target``, checks the copy and counts its leads.

    Raises:
        BackupError: The store or the copy is damaged, or the store holds no leads table.
        StoreBusyError: The store stayed locked for ``busy_timeout`` seconds.
        sqlite3.Error: The copy could not be written.
    """

    def progress(status: int, _remaining: int, _total: int) -> None:
        # SQLite waited for the busy timeout already; the driver would try again for ever.
        if status in {sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED}:
            raise StoreBusyError(
                f"The lead store {store} is busy: another command is writing to it. Try again."
            )

    # mode=rw: never create a store, but let SQLite recover one after a crash.
    uri = f"{store.resolve().as_uri()}?mode=rw"
    with (
        closing(sqlite3.connect(uri, uri=True, timeout=busy_timeout)) as source,
        closing(sqlite3.connect(target)) as copy,
    ):
        source.backup(copy, progress=progress)
        problems = [str(row[0]) for row in copy.execute("PRAGMA integrity_check(1)")]
        if problems != ["ok"]:
            raise BackupError(f"The lead store {store} is damaged: {' '.join(problems)}")
        if copy.execute("SELECT 1 FROM sqlite_master WHERE name = 'leads'").fetchone() is None:
            raise BackupError(f"{store} is not a lead store.")
        return int(copy.execute("SELECT count(*) FROM leads").fetchone()[0])


def back_up(
    store: Path, target: Path, *, force: bool = False, busy_timeout: float = BUSY_TIMEOUT
) -> int:
    """Writes a checked copy of the lead store.

    ``target`` is only replaced once the copy is complete and has passed SQLite's integrity
    check. It gets the store's file permissions.

    Args:
        store: The lead store file.
        target: The file to write.
        force: Replace an existing file; the store itself is never replaced.
        busy_timeout: Seconds to wait for another command's lock.

    Returns:
        How many leads the copy holds.

    Raises:
        BackupError: There is no store, ``target`` is the store or exists already without
            ``force``, the store is damaged, or the copy cannot be written.
        StoreBusyError: The store stayed locked for ``busy_timeout`` seconds.
    """
    if not store.is_file():
        raise BackupError(f"There is no lead store at {store}.")
    part: Path | None = None
    try:
        _refuse_live_store(store, target)
        if target.exists() and not force:
            raise BackupError(f"{target} already exists; use --force to replace it.")
        handle, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
        os.close(handle)
        part = Path(name)
        leads = _copy(store, part, busy_timeout)
        shutil.copymode(store, part)
        part.replace(target)
    except sqlite3.Error as exc:
        raise BackupError(f"Cannot back up {store}: {exc}.") from exc
    except OSError as exc:
        raise BackupError(f"Cannot write {target}: {exc.strerror or exc}.") from exc
    finally:
        if part is not None:
            for path in (part, *(part.with_name(part.name + suffix) for suffix in _SIDE_FILES)):
                path.unlink(missing_ok=True)
    return leads
