"""The cost ledger: one JSON line per successful LLM call."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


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
    with path.open("a", encoding="utf-8") as f:
        f.write(record.model_dump_json() + "\n")


def read(path: Path) -> list[UsageRecord]:
    """Reads every record from the ledger.

    Args:
        path: The ledger file.

    Returns:
        The records in file order; empty when the file does not exist. Blank lines are skipped.
    """
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [UsageRecord.model_validate_json(line) for line in lines if line.strip()]


def on_day(records: Iterable[UsageRecord], day: date) -> list[UsageRecord]:
    """Returns the records written on one UTC day.

    Args:
        records: Ledger records.
        day: The UTC date to keep.

    Returns:
        The matching records, in order.
    """
    return [r for r in records if r.day == day]


def spent(records: Iterable[UsageRecord], *, task: str | None = None) -> float:
    """Sums the cost of records, optionally of one task only.

    Args:
        records: Ledger records.
        task: Only count records of this task; ``None`` counts all.

    Returns:
        The total cost in USD.
    """
    return sum(r.cost_usd for r in records if task is None or r.task == task)
