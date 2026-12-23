"""Repository-wide pytest fixtures."""

from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest


@pytest.fixture(autouse=True)
def plain_terminal(monkeypatch: pytest.MonkeyPatch) -> None:
    """Make Rich/Typer output plain text of a fixed width in every environment.

    CI runners (GitHub Actions sets ``GITHUB_ACTIONS``) and ``FORCE_COLOR`` make Rich emit
    ANSI escape codes, which split option names in ``--help`` output that tests search.
    """
    for var in ("FORCE_COLOR", "GITHUB_ACTIONS", "TTY_COMPATIBLE", "TTY_INTERACTIVE"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("NO_COLOR", "1")
    monkeypatch.setenv("TERM", "dumb")
    monkeypatch.setenv("COLUMNS", "200")


@pytest.fixture(autouse=True)
def root_logger() -> Iterator[None]:
    """Put the root logger back after every test, so no test depends on which one ran before.

    The command lines configure it for the whole process: they set its level and may replace
    its handlers, ``caplog``'s included.
    """
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)
