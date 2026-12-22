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
        allowed_niches: Niches that ``qualify`` accepts, separated by commas
            (``OUTREEL_ALLOWED_NICHES``); any niche when unset.
        sender_name: Who signs intro messages, e.g. a person or business name
            (``OUTREEL_SENDER_NAME``); required to draft.
        sender_address: The sender's postal address on one line, as CAN-SPAM asks
            (``OUTREEL_SENDER_ADDRESS``); required to draft.
        sender_email: The address messages come from and opt-outs go to
            (``OUTREEL_SENDER_EMAIL``); required to export.
    """

    model_config = SettingsConfigDict(
        env_prefix="OUTREEL_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    agent_db: Path = DEFAULT_DB
    allowed_niches: str = ""
    sender_name: str | None = None
    sender_address: str | None = None
    sender_email: str | None = None
