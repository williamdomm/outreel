"""Logging setup shared by the ``outreel-*`` command lines."""

from __future__ import annotations

import json
import logging
import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Self

import typer
from pydantic import SecretStr
from rich.console import Console
from rich.logging import RichHandler


class _Choice(StrEnum):
    """A setting with a few allowed names, matched in any letter case."""

    @classmethod
    def _missing_(cls, value: object) -> Self | None:
        """Finds the member whose name matches ``value`` ignoring case, e.g. ``"debug"``.

        Args:
            value: The value that matched no member exactly.

        Returns:
            The matching member, or ``None`` (so the lookup raises `ValueError`).
        """
        if isinstance(value, str):
            return cls.__members__.get(value.strip().upper())
        return None

    @classmethod
    def choices(cls) -> str:
        """Returns the allowed values as one comma-separated string, for messages."""
        return ", ".join(member.value for member in cls)


class LogLevel(_Choice):
    """A logging level the command lines accept; names are matched in any letter case."""

    DEBUG = "DEBUG"
    INFO = "INFO"
    WARNING = "WARNING"
    ERROR = "ERROR"
    CRITICAL = "CRITICAL"


class LogFormat(_Choice):
    """How the command lines write log records to stderr; matched in any letter case."""

    RICH = "rich"
    JSON = "json"


_OWN_LOGGERS = ("outreel_llm", "outreel_studio", "outreel_agent", "outreel_web")
_MIN_SECRET = 8
_secrets: set[str] = set()

_REDACTIONS = (
    # Email addresses, also percent-encoded ones in URLs.
    (re.compile(r"""[^\s<>"'(),;:/=?&]{1,64}(?:@|%40)[^\s<>"'(),;:/?&]+"""), "[email]"),
    # The provider's reply that Pydantic AI appends to its errors; it may quote the prompt.
    (re.compile(r", body:\s.*", re.DOTALL), ", body: [omitted]"),
    # The rejected value in a Pydantic validation error.
    (re.compile(r"input_value=.*?(?=, input_type=)", re.DOTALL), "input_value=[omitted]"),
)


def hide_secret(secret: SecretStr) -> None:
    """Makes JSON log lines show ``[secret]`` wherever they would contain this value.

    Args:
        secret: The value, e.g. an API key. One shorter than 8 characters is ignored: it
            would match ordinary text.
    """
    value = secret.get_secret_value()
    if len(value) >= _MIN_SECRET:
        _secrets.add(value)


def _redact(text: str) -> str:
    """Removes known secrets, email addresses and quoted provider or input data."""
    for secret in _secrets:
        text = text.replace(secret, "[secret]")
    for pattern, replacement in _REDACTIONS:
        text = pattern.sub(replacement, text)
    return text


class JsonFormatter(logging.Formatter):
    """Formats a record as one JSON object on one line, for log collectors.

    The keys are ``time`` (ISO 8601, UTC), ``level``, ``logger``, ``message`` and, only when
    the record carries one, ``exception`` (the traceback). API keys given to `hide_secret`,
    email addresses, provider replies and rejected input values are replaced. A record whose
    text holds other data that must not be collected (such as an operator's note on a lead)
    passes ``extra={"safe_message": ...}``, which is written instead of its message.
    """

    def format(self, record: logging.LogRecord) -> str:
        """Returns the JSON line for a record, without a line break.

        Args:
            record: The log record.
        """
        message = getattr(record, "safe_message", None)
        line = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": _redact(message if isinstance(message, str) else record.getMessage()),
        }
        if record.exc_info and record.exc_info[0] is not None:
            line["exception"] = _redact(self.formatException(record.exc_info))
        # ASCII only, so no console encoding and no Unicode line separator can break a line.
        return json.dumps(line)


class _JsonHandler(logging.StreamHandler):  # type: ignore[type-arg]
    """Writes `JsonFormatter` lines to stderr.

    DEBUG records of other libraries are dropped: they can hold request bodies (prompts).
    """

    def __init__(self) -> None:
        super().__init__()
        self.setFormatter(JsonFormatter())
        self.addFilter(self._allowed)

    @staticmethod
    def _allowed(record: logging.LogRecord) -> bool:
        """Tells whether the record is ours or at least INFO."""
        return record.levelno >= logging.INFO or record.name.split(".")[0] in _OWN_LOGGERS


def echo_error(
    message: str,
    logger: logging.Logger,
    level: int = logging.ERROR,
    *,
    safe_message: str | None = None,
) -> None:
    """Shows a command's error message on stderr, as a JSON line when logs are JSON.

    It is shown at every ``--log-level``, as it says why the command failed.

    Args:
        message: The message.
        logger: The command line's logger, named in the JSON line.
        level: The level in the JSON line.
        safe_message: Written in the JSON line instead of ``message``, when that holds data
            that must not be collected (see `JsonFormatter`).
    """
    extra = {"safe_message": safe_message}
    handlers = [h for h in logging.getLogger().handlers if isinstance(h, _JsonHandler)]
    if not handlers:
        typer.echo(message, err=True)
    for handler in handlers:
        record = logger.makeRecord(logger.name, level, __file__, 0, message, (), None, extra=extra)
        handler.handle(record)


def configure_logging(
    level: LogLevel | str = LogLevel.INFO, log_format: LogFormat | str = LogFormat.RICH
) -> None:
    """Sends log records to stderr, through Rich or as JSON lines.

    Calling it again changes the level and format; there is never more than one handler.
    Libraries never call this; they use ``logging.getLogger(__name__)``.

    Args:
        level: The level, or its name in any letter case, e.g. ``"INFO"`` or ``"debug"``.
        log_format: ``"rich"`` for people or ``"json"`` for log collectors (see
            `JsonFormatter`).

    Raises:
        ValueError: ``level`` or ``log_format`` is not one of the allowed names.
    """
    resolved = LogLevel(level)
    root = logging.getLogger()
    if LogFormat(log_format) is LogFormat.JSON:
        logging.basicConfig(handlers=[_JsonHandler()], force=True)
    elif not any(isinstance(h, RichHandler) for h in root.handlers):
        logging.basicConfig(
            format="%(message)s",
            datefmt="[%X]",
            handlers=[RichHandler(console=Console(stderr=True), show_path=False)],
            force=True,
        )
    root.setLevel(resolved.value)
