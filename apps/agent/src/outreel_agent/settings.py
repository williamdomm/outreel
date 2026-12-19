"""Agent settings (``OUTREEL_*`` environment variables or ``.env``)."""

from __future__ import annotations

from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_DB = Path("data/agent.db")
"""Lead store used when neither ``--db`` nor ``OUTREEL_AGENT_DB`` is given."""


class AgentSettings(BaseSettings):
    """Agent settings read from ``OUTREEL_*`` environment variables or ``.env``.

    Attributes:
        agent_db: The SQLite lead store (``OUTREEL_AGENT_DB``); a relative path is taken
            from the working directory.
    """

    model_config = SettingsConfigDict(
        env_prefix="OUTREEL_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    agent_db: Path = DEFAULT_DB
