"""Logging setup shared by the ``outreel-*`` command lines."""

from __future__ import annotations

import logging
from enum import StrEnum

from rich.console import Console
from rich.logging import RichHandler


class LogLevel(StrEnum):
    """A logging level the command lines accept; names are matched in any letter case."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"

    @classmethod
    def _missing_(cls, value: object) -> LogLevel | None:
        """Finds the level whose name matches ``value`` ignoring case, e.g. ``"debug"``.

        Args:
            value: The value that matched no member exactly.

        Returns:
            The matching level, or ``None`` (so the lookup raises `ValueError`).
        """
        if isinstance(value, str):
            return cls.__members__.get(value.strip().upper())
        return None

    @classmethod
    def choices(cls) -> str:
        """Returns the level names as one comma-separated string, for messages."""
        return ", ".join(level.value for level in cls)


def configure_logging(level: LogLevel | str = LogLevel.INFO) -> None:
    """Sends log records to stderr through Rich, once per process.

    Calling it again only changes the level. Libraries never call this; they use
    ``logging.getLogger(__name__)``.

    Args:
        level: The level, or its name in any letter case, e.g. ``"INFO"`` or ``"debug"``.

    Raises:
        ValueError: ``level`` is not one of the `LogLevel` names.
    """
    resolved = LogLevel(level)
    root = logging.getLogger()
    if not any(isinstance(h, RichHandler) for h in root.handlers):
        logging.basicConfig(
            format="%(message)s",
            datefmt="[%X]",
            handlers=[RichHandler(console=Console(stderr=True), show_path=False)],
            force=True,
        )
    root.setLevel(resolved.value)
