"""Logging setup shared by the ``outreel-*`` command lines."""

from __future__ import annotations

import logging

from rich.console import Console
from rich.logging import RichHandler


def configure_logging(level: str = "INFO") -> None:
    """Sends log records to stderr through Rich, once per process.

    Calling it again only changes the level. Libraries never call this; they use
    ``logging.getLogger(__name__)``.

    Args:
        level: Level name, e.g. ``"INFO"`` or ``"DEBUG"``.
    """
    root = logging.getLogger()
    if not any(isinstance(h, RichHandler) for h in root.handlers):
        logging.basicConfig(
            format="%(message)s",
            datefmt="[%X]",
            handlers=[RichHandler(console=Console(stderr=True), show_path=False)],
            force=True,
        )
    root.setLevel(level.upper())
