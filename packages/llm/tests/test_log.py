from __future__ import annotations

import logging
from collections.abc import Iterator

import pytest
from rich.logging import RichHandler

from outreel_llm import LogLevel, configure_logging


@pytest.fixture
def restore_root() -> Iterator[None]:
    root = logging.getLogger()
    handlers, level = root.handlers[:], root.level
    yield
    root.handlers[:] = handlers
    root.setLevel(level)


@pytest.mark.usefixtures("restore_root")
def test_configure_logging_is_idempotent() -> None:
    configure_logging("debug")
    configure_logging("WARNING")
    root = logging.getLogger()
    assert sum(isinstance(h, RichHandler) for h in root.handlers) == 1
    assert root.level == logging.WARNING


def test_log_level_ignores_case() -> None:
    assert LogLevel("debug") is LogLevel.DEBUG
    assert LogLevel(" Warning ") is LogLevel.WARNING
    with pytest.raises(ValueError, match="loud"):
        LogLevel("loud")


@pytest.mark.usefixtures("restore_root")
def test_configure_logging_accepts_enum() -> None:
    configure_logging(LogLevel.ERROR)
    assert logging.getLogger().level == logging.ERROR
    with pytest.raises(ValueError, match="loud"):
        configure_logging("loud")
