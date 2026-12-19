"""Shared fixtures: a scratch working directory and a lead store in ``tmp_path``."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from outreel_agent.store import LeadStore


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Runs every test in an empty folder with no agent or logging settings."""
    for var in ("OUTREEL_AGENT_DB", "OUTREEL_LOG_LEVEL"):
        monkeypatch.delenv(var, raising=False)
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[LeadStore]:
    """An empty lead store in a temporary file."""
    with LeadStore(tmp_path / "db" / "agent.db") as opened:
        yield opened
