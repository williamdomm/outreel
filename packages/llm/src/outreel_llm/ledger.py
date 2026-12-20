"""The cost ledger: one JSON line per successful LLM call."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path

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

    @property
    def day(self) -> date | None:
        """The UTC date of `at`, or ``None`` when `at` is not an ISO 8601 time.

        A time without an offset is taken as UTC.
        """
        try:
            moment = datetime.fromisoformat(self.at)
        except ValueError:
            return None
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(UTC).date()


def append(path: Path, record: UsageRecord) -> None:
    """Appends one record to the ledger, creating the file and its folder if needed.

    Args:
        path: The ledger file.
        record: The record to write.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    # After an append cut short, start on a fresh line so the new record stays readable.
    lead = "\n" if _ends_mid_line(path) else ""
    with path.open("a", encoding="utf-8") as f:
        f.write(lead + record.model_dump_json() + "\n")


def _ends_mid_line(path: Path) -> bool:
    """Tells whether a non-empty file lacks a trailing newline.

    Args:
        path: The file to check; a missing file counts as not mid-line.

    Returns:
        ``True`` when the last byte is not a line break.
    """
    if not path.exists() or path.stat().st_size == 0:
        return False
    with path.open("rb") as f:
        f.seek(-1, 2)
        return f.read(1) not in (b"\n", b"\r")


def read(path: Path) -> list[UsageRecord]:
    """Reads every record from the ledger.

    Blank lines are skipped. A last line that has no trailing newline and does not parse is
    taken as an append cut short (a crash mid-write): it is skipped with a warning. Any other
    line that does not parse is an error, so spending caps never silently undercount.

    Args:
        path: The ledger file.

    Returns:
        The records in file order; empty when the file does not exist.

    Raises:
        LedgerError: A line other than an unterminated last line is not a valid record.
    """
    if not path.exists():
        return []
    text = path.read_text(encoding="utf-8")
    lines = text.splitlines()
    truncated_tail = bool(text) and not text.endswith(("\n", "\r"))
    records: list[UsageRecord] = []
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            records.append(UsageRecord.model_validate_json(line))
        except ValidationError as e:
            if truncated_tail and number == len(lines):
                logger.warning(
                    "Ledger %s line %d is an incomplete last record; skipped it", path, number
                )
                continue
            raise LedgerError(
                f"Ledger {path} line {number} is not a valid record: {_reason(e)}"
            ) from e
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
