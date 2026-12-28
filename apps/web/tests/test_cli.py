"""The command that starts the interface."""

from __future__ import annotations

from typing import Any

import pytest
import uvicorn
from typer.testing import CliRunner

from outreel_web.cli import app

runner = CliRunner()


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Replaces the server; returns the options it was started with."""
    calls: list[dict[str, Any]] = []
    monkeypatch.setattr(uvicorn, "run", lambda app, **options: calls.append(options))
    monkeypatch.setattr("outreel_web.cli._port_taken", lambda port: port == 9999)
    return calls


def test_only_this_computer_is_served(served: list[dict[str, Any]]) -> None:
    result = runner.invoke(app, ["--no-open", "--port", "8400"])
    assert result.exit_code == 0, result.output
    assert "http://localhost:8400" in result.output
    assert (served[0]["host"], served[0]["port"]) == ("127.0.0.1", 8400)


def test_taken_port(served: list[dict[str, Any]]) -> None:
    result = runner.invoke(app, ["--no-open", "--port", "9999"])
    assert result.exit_code == 1
    assert "in use" in result.output
    assert not served


def test_bad_settings(served: list[dict[str, Any]], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OUTREEL_DAILY_SEND_CAP", "many")
    result = runner.invoke(app, ["--no-open"])
    assert result.exit_code == 1
    assert "Traceback" not in result.output
    assert not served


def test_version() -> None:
    result = runner.invoke(app, ["--version"])
    assert result.output.startswith("outreel-web ")
