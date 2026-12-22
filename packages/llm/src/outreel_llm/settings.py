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
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict

from .log import LogFormat, LogLevel

ENV_FILE = Path(".env")
"""Name of the dotenv file read from the repository root and the working directory."""


class Settings(BaseSettings):
    """Settings read from ``OUTREEL_*`` environment variables or ``.env``.

    Attributes:
        llm_config: Path of the LLM config file (``OUTREEL_LLM_CONFIG``); searched for when unset.
        log_level: Logging level for the command lines (``OUTREEL_LOG_LEVEL``), one of the
            `LogLevel` names in any letter case.
        log_format: How the command lines write logs (``OUTREEL_LOG_FORMAT``), ``rich`` or
            ``json`` in any letter case.
    """

    model_config = SettingsConfigDict(
        env_prefix="OUTREEL_", env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore"
    )

    llm_config: Path | None = None
    log_level: LogLevel = LogLevel.INFO
    log_format: LogFormat = LogFormat.RICH


class SettingsError(ValueError):
    """An ``OUTREEL_*`` setting has a value that is not allowed.

    The message is one line that names the variable, ready to show to a user.
    """


def load_settings() -> Settings:
    """Reads `Settings`, turning a bad value into a one-line `SettingsError`.

    Returns:
        The settings.

    Raises:
        SettingsError: A variable has a value that is not allowed, e.g.
            ``OUTREEL_LOG_LEVEL=loud``.
    """
    try:
        return Settings()
    except ValidationError as e:
        raise SettingsError(_describe(e)) from e


def _describe(error: ValidationError) -> str:
    """Formats settings validation errors as one line naming each variable.

    Args:
        error: The Pydantic validation error from `Settings`.

    Returns:
        E.g. ``"OUTREEL_LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL
        (got 'loud')."``.
    """
    choices = {"log_level": LogLevel.choices(), "log_format": LogFormat.choices()}
    items = []
    for err in error.errors():
        field = str(err["loc"][0]) if err["loc"] else ""
        var = f"OUTREEL_{field.upper()}"
        if field in choices:
            items.append(f"{var} must be one of {choices[field]} (got {err['input']!r}).")
        else:
            items.append(f"{var}: {err['msg']}.")
    return " ".join(items)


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
