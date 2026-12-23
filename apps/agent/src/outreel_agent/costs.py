"""What the LLM calls for each lead cost (NFR-1), from the gateway's ledger.

Every call for a lead is recorded with the reference ``lead:<id>``, never with its name or
address. Calls recorded by 0.5.0 and older name no lead and are not counted. Ids belong to one lead
store: when several stores share one ledger, leads with the same id share their cost.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date

from outreel_llm import LLM, ConfigError, LedgerError, UsageRecord
from outreel_llm.ledger import read

from .store import LeadRecord

logger = logging.getLogger(__name__)

TARGET_USD = 0.01
"""Most the LLM calls for one lead should cost through the whole pipeline (NFR-1)."""


@dataclass
class LeadCost:
    """The recorded LLM calls for one lead.

    Attributes:
        calls: How many.
        usd: Their cost in USD.
        last_day: UTC day of the latest one.
    """

    calls: int = 0
    usd: float = 0.0
    last_day: date = date.min

    @property
    def above_target(self) -> bool:
        """Whether the calls cost more than `TARGET_USD`, float noise aside."""
        return round(self.usd, 6) > TARGET_USD


def reference(lead: LeadRecord) -> str:
    """What a call for this lead is recorded with, e.g. ``"lead:3"``."""
    return f"lead:{lead.id}"


def load_records() -> list[UsageRecord] | None:
    """Reads the ledger named in ``config/llm.toml``; no key is needed.

    Returns:
        Its records, or ``None``, with the reason logged, when there is no usable config or
        the ledger cannot be read.
    """
    try:
        path = LLM.load().ledger_path
        return read(path) if path is not None else None
    except ConfigError as exc:
        logger.info("LLM cost not shown: %s", exc)
    except (LedgerError, OSError) as exc:
        logger.warning("LLM cost not shown: %s", exc)
    return None


def cost_by_lead(
    records: Iterable[UsageRecord], leads: Iterable[LeadRecord]
) -> dict[int, LeadCost]:
    """Sums the ledger per lead.

    A call older than the lead belongs to an earlier store that used the same id and is left
    out.

    Args:
        records: Ledger records.
        leads: The leads of the store.

    Returns:
        The cost by lead id, for the leads with recorded calls.
    """
    by_reference = {reference(lead): lead for lead in leads}
    costs: dict[int, LeadCost] = {}
    for record in records:
        lead = by_reference.get(record.reference or "")
        moment = record.moment
        # The ledger keeps whole seconds.
        if (
            lead is None
            or moment is None
            or moment < lead.created_at.replace(microsecond=0, tzinfo=UTC)
        ):
            continue
        cost = costs.setdefault(lead.id, LeadCost())
        cost.calls += 1
        cost.usd += record.cost_usd
        cost.last_day = max(cost.last_day, moment.date())
    return costs


def lead_line(cost: LeadCost | None) -> str:
    """One lead's cost in a line, against the target."""
    if cost is None:
        return "LLM cost: no calls recorded for this lead"
    calls = f"{cost.calls} call{'' if cost.calls == 1 else 's'}"
    against = "above the target of" if cost.above_target else "target: at most"
    return f"LLM cost: ${cost.usd:.5f} in {calls} ({against} ${TARGET_USD:.2f} per lead)"


def summary_line(costs: Mapping[int, LeadCost], since: date | None = None) -> str:
    """The average cost per lead in a line, against the target.

    Args:
        costs: From `cost_by_lead`.
        since: Only leads with a call on or after this UTC day, each with its whole cost.
    """
    chosen = {k: cost for k, cost in costs.items() if since is None or cost.last_day >= since}
    if not chosen:
        return "LLM cost per lead: - (no calls recorded)"
    average = sum(cost.usd for cost in chosen.values()) / len(chosen)
    top = max(chosen, key=lambda lead_id: chosen[lead_id].usd)
    above = sum(cost.above_target for cost in chosen.values())
    return (
        f"LLM cost per lead: ${average:.5f} on average over {len(chosen)} "
        f"lead{'' if len(chosen) == 1 else 's'} with calls (target: at most ${TARGET_USD:.2f}); "
        f"highest ${chosen[top].usd:.5f} (lead {top}), {above} above the target"
    )
