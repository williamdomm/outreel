"""Process settings (``OUTREEL_*``) and API key lookup.

Keys are looked up by the variable name each provider declares in ``config/llm.toml``
(``api_key_env``): first in the process environment, then in ``.env`` files. They are
returned as `pydantic.SecretStr` and never copied into ``os.environ`` or logged.
"""

from __future__ import annotations

import os
from collections.abc import Iterable
from pathlib import Path

from dotenv import dotenv_values
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ENV_FILE = Path(".env")
"""Name of the dotenv file read from the repository root and the working directory."""


class Settings(BaseSettings):
    """Settings read from ``OUTREEL_*`` environment variables or ``.env``.

    Attributes:
        llm_config: Path of the LLM config file (``OUTREEL_LLM_CONFIG``); searched for when unset.
        log_level: Logging level for the command lines (``OUTREEL_LOG_LEVEL``).
    """

    model_config = SettingsConfigDict(
        env_prefix="OUTREEL_", env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore"
    )

    llm_config: Path | None = None
    log_level: str = "INFO"


def env_files(repo_root: Path | None) -> list[Path]:
    """Returns the ``.env`` files to read, in priority order.

    Args:
        repo_root: Repository root (the folder above ``config/``), or ``None``.

    Returns:
        The repository root's ``.env`` (if a root is given), then the working directory's.
    """
    files = [repo_root / ENV_FILE] if repo_root is not None else []
    cwd_file = Path.cwd() / ENV_FILE
    if cwd_file not in files:
        files.append(cwd_file)
    return files


def resolve_api_key(var: str, dotenv_files: Iterable[Path] = ()) -> SecretStr | None:
    """Looks up an API key by environment variable name.

    The process environment wins over ``.env`` files; earlier files win over later ones.
    A blank value counts as missing.

    Args:
        var: Environment variable name, e.g. ``"OPENROUTER_API_KEY"``.
        dotenv_files: ``.env`` files to read when the variable is not in the environment.

    Returns:
        The key, or ``None`` when no non-blank value was found.
    """
    value = os.environ.get(var, "").strip()
    if value:
        return SecretStr(value)
    for path in dotenv_files:
        if not path.is_file():
            continue
        value = (dotenv_values(path).get(var) or "").strip()
        if value:
            return SecretStr(value)
    return None
