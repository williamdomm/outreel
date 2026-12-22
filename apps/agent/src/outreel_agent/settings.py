"""Agent settings (``OUTREEL_*`` environment variables or ``.env``)."""

from __future__ import annotations

from pathlib import Path

from pydantic import Field, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from outreel_llm.settings import SettingsError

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
        daily_send_cap: Most messages sent by hand per UTC day (``OUTREEL_DAILY_SEND_CAP``);
            ``mark-sent`` and ``export`` refuse to go beyond it, and 0 pauses both.
    """

    model_config = SettingsConfigDict(
        env_prefix="OUTREEL_", env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    agent_db: Path = DEFAULT_DB
    allowed_niches: str = ""
    sender_name: str | None = None
    sender_address: str | None = None
    sender_email: str | None = None
    daily_send_cap: int = Field(default=20, ge=0)


def load_agent_settings() -> AgentSettings:
    """Reads `AgentSettings`, turning a bad value into a one-line error.

    Raises:
        SettingsError: A variable has a value that is not allowed.
    """
    try:
        return AgentSettings()
    except ValidationError as exc:
        raise SettingsError(
            " ".join(
                f"OUTREEL_{str(error['loc'][0]).upper()}: {error['msg']} (got {error['input']!r})."
                for error in exc.errors()
            )
        ) from exc
