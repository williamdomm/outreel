"""The cost ledger: one JSON line per successful LLM call."""

from __future__ import annotations

import logging
import os
from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path
from typing import BinaryIO

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_serializer

from .errors import LLMError

logger = logging.getLogger(__name__)


class LedgerError(LLMError):
    """A ledger line is not a valid record, so spending cannot be counted safely."""


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def today() -> date:
    """Returns today's date in UTC, the day spending caps count against."""
    return datetime.now(UTC).date()


class UsageRecord(BaseModel):
    """What one call used and cost.

    Attributes:
        task: Task name the call was routed for.
        model: Model alias from the config.
        model_id: The provider's model id.
        provider: Provider name from the config (``"test"`` for model overrides).
        input_tokens: Input tokens, including cache reads and writes.
        output_tokens: Output tokens.
        cache_read_tokens: Input tokens read from the prompt cache.
        cost_usd: Cost of the call in USD.
        seconds: Wall-clock duration of the call.
        at: When the call finished, ISO 8601 UTC to the second.
        reference: What the call was for, e.g. ``"lead:3"``; ``None`` when the caller named
            nothing, and for lines of 0.5.0 and older.
    """

    # Old rows may carry fields this version no longer writes; ignore them.
    model_config = ConfigDict(extra="ignore")

    task: str
    model: str
    model_id: str = ""
    provider: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0
    at: str = Field(default_factory=_now)
    reference: str | None = None

    @property
    def moment(self) -> datetime | None:
        """`at` as a UTC time, or ``None`` when it is not an ISO 8601 time.

        A time without an offset is taken as UTC.
        """
        try:
            moment = datetime.fromisoformat(self.at)
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(UTC)

    @property
    def day(self) -> date | None:
        """The UTC date of `at`, or ``None`` when `at` is not an ISO 8601 time."""
        moment = self.moment
        return moment.date() if moment is not None else None


def append(path: Path, record: UsageRecord) -> None:
    """Appends one record to the ledger, creating the file and its folder if needed.

    A last line with no trailing newline is an earlier append cut short (a crash mid-write).
    When it is not a valid record it is cut off the file with a warning, so the new record
    starts a clean line and later reads do not find a damaged line in the middle; when it is
    a valid record, only the missing newline is added. A record without a reference is written
    without that key.

    Args:
        path: The ledger file.
        record: The record to write.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # "a+b": writes always go to the end, and the file can still be read and truncated.
    with path.open("a+b") as f:
        lead = _settle_tail(f, path)
        f.write(lead + record.model_dump_json(exclude_none=True).encode("utf-8") + b"\n")


_NEWLINES = (b"\n", b"\r")
"""The line ends the ledger may use."""

_TAIL_CHUNK = 4096
"""Bytes read at a time while looking back for the start of the last line."""


def _settle_tail(f: BinaryIO, path: Path) -> bytes:
    """Deals with an unterminated last line before an append.

    Args:
        f: The ledger, open for reading and appending in binary mode.
        path: The ledger file, for the warning.

    Returns:
        The bytes to write before the new record: a newline when the unterminated last line
        is a valid record, otherwise nothing (an invalid one is truncated away).
    """
    size = f.seek(0, os.SEEK_END)
    if size == 0:
        return b""
    f.seek(size - 1)
    if f.read(1) in _NEWLINES:
        return b""
    start = size
    tail = b""
    while start > 0:
        step = min(_TAIL_CHUNK, start)
        start -= step
        f.seek(start)
        chunk = f.read(step)
        cut = max(chunk.rfind(b"\n"), chunk.rfind(b"\r"))
        if cut >= 0:
            start += cut + 1
            tail = chunk[cut + 1 :] + tail
            break
        tail = chunk + tail
    if _parse(tail) is not None:
        return b"\n"
    f.truncate(start)
    logger.warning(
        "Ledger %s ended in an incomplete record (%d bytes); removed it before appending",
        path,
        len(tail),
    )
    return b""


def _parse(line: bytes) -> UsageRecord | None:
    """Parses one ledger line, or returns ``None`` when it is not a valid UTF-8 record."""
    try:
        return UsageRecord.model_validate_json(line.decode("utf-8"))
    except (UnicodeDecodeError, ValidationError):
        return None


def read(path: Path) -> list[UsageRecord]:
    """Reads every record from the ledger.

    Blank lines are skipped. A last line that has no trailing newline and does not parse is
    taken as an append cut short (a crash mid-write): it is skipped with a warning, and the
    next `append` removes it. Any other line that does not parse, or is not UTF-8 text, is
    an error, so spending caps never silently undercount.

    Args:
        path: The ledger file.

    Returns:
        The records in file order; empty when the file does not exist.

    Raises:
        LedgerError: A line other than an unterminated last line is not a valid record.
    """
    if not path.exists():
        return []
    data = path.read_bytes()
    lines = data.splitlines()
    truncated_tail = bool(data) and not data.endswith(_NEWLINES)
    records: list[UsageRecord] = []
    for number, raw in enumerate(lines, start=1):
        try:
            line = raw.decode("utf-8")
            if not line.strip():
                continue
            records.append(UsageRecord.model_validate_json(line))
        except (UnicodeDecodeError, ValidationError) as e:
            if truncated_tail and number == len(lines):
                logger.warning(
                    "Ledger %s line %d is an incomplete last record; skipped it", path, number
                )
                continue
            reason = _reason(e) if isinstance(e, ValidationError) else "not UTF-8 text"
            raise LedgerError(f"Ledger {path} line {number} is not a valid record: {reason}") from e
    return records


def _reason(error: ValidationError) -> str:
    """Returns a short, one-line reason from a validation error.

    Args:
        error: The error raised while parsing one ledger line.

    Returns:
        The first problem, such as ``"Invalid JSON: expected value at line 1 column 1"``.
    """
    first = error.errors(include_url=False)[0]
    where = ".".join(str(part) for part in first["loc"])
    message = " ".join(str(first["msg"]).split())
    return f"{where}: {message}" if where else message


def on_day(records: Iterable[UsageRecord], day: date) -> list[UsageRecord]:
    """Returns the records written on one UTC day.

    Args:
        records: Ledger records.
        day: The UTC date to keep.

    Returns:
        The matching records, in order.
    """
    return [r for r in records if r.day == day]


def since(records: Iterable[UsageRecord], day: date) -> list[UsageRecord]:
    """Returns the records written on or after one UTC day.

    Args:
        records: Ledger records.
        day: The first UTC date to keep (inclusive).

    Returns:
        The matching records, in order. Records whose `at` is not an ISO 8601 time are dropped.
    """
    return [r for r in records if (d := r.day) is not None and d >= day]


class Totals(BaseModel):
    """Calls, tokens and cost summed over ledger records.

    Attributes:
        calls: Number of calls.
        input_tokens: Input tokens.
        output_tokens: Output tokens.
        cost_usd: Cost in USD (serialized rounded to 6 decimals, hiding float sum noise).
    """

    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0

    @field_serializer("cost_usd")
    def _round_cost(self, value: float) -> float:
        return round(value, 6)

    def add(self, record: UsageRecord) -> None:
        """Adds one record to the totals.

        Args:
            record: The record to count.
        """
        self.calls += 1
        self.input_tokens += record.input_tokens
        self.output_tokens += record.output_tokens
        self.cost_usd += record.cost_usd


class GroupTotals(Totals):
    """Totals for one value of the grouping field.

    Attributes:
        key: The value of the field the records were grouped by.
    """

    key: str


def group(records: Iterable[UsageRecord], field: str) -> list[GroupTotals]:
    """Sums records per value of one field, most expensive first.

    Args:
        records: Ledger records.
        field: A `UsageRecord` field name, such as ``"task"``, ``"model"`` or ``"provider"``.

    Returns:
        One `GroupTotals` per distinct value; ties in cost keep first-seen order.
    """
    groups: dict[str, GroupTotals] = {}
    for r in records:
        key = str(getattr(r, field))
        groups.setdefault(key, GroupTotals(key=key)).add(r)
    return sorted(groups.values(), key=lambda g: -g.cost_usd)


def spent(records: Iterable[UsageRecord], *, task: str | None = None) -> float:
    """Sums the cost of records, optionally of one task only.

    Args:
        records: Ledger records.
        task: Only count records of this task; ``None`` counts all.

    Returns:
        The total cost in USD.
    """
    return sum(r.cost_usd for r in records if task is None or r.task == task)
