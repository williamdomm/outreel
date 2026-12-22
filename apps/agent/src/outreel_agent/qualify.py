"""Decide by rules which enriched leads are worth a demo (FR-A3).

A lead qualifies when it has an email address, is not on the suppression list, is in an
allowed niche (when niches are configured) and nobody at that business was contacted, is
being worked on or was rejected as another lead. No LLM is involved.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

from .leads import LeadState
from .store import LeadRecord, Qualification, SuppressionList

IDLE_STATES = frozenset({LeadState.NEW, LeadState.ENRICHED, LeadState.SKIPPED})
"""States in which a lead was neither chosen for outreach nor contacted."""

CONTACTED_STATES = frozenset(
    {LeadState.SENT, LeadState.REPLIED, LeadState.WON, LeadState.LOST, LeadState.UNSUBSCRIBED}
)
"""States a lead reaches only once its business was, or asked not to be, contacted."""


def parse_niches(values: Iterable[str]) -> frozenset[str]:
    """Reads niche names, each value holding one or several separated by commas.

    Returns:
        The names with spaces collapsed and letter case dropped; blank ones are left out.
    """
    names = (" ".join(name.split()).casefold() for value in values for name in value.split(","))
    return frozenset(name for name in names if name)


def _same_business(lead: LeadRecord, other: LeadRecord) -> bool:
    """Whether two leads share an email address or one's domain is a subdomain of the other's."""
    if lead.email and other.email and lead.email.lower() == other.email.lower():
        return True
    return lead.domain.endswith(f".{other.domain}") or other.domain.endswith(f".{lead.domain}")


def problems(
    lead: LeadRecord,
    niches: frozenset[str],
    suppressions: SuppressionList,
    chosen: Iterable[LeadRecord],
) -> list[str]:
    """Lists every rule a lead breaks.

    Args:
        lead: The lead.
        niches: Allowed niches from `parse_niches`; empty allows any, known or not.
        suppressions: The suppression list.
        chosen: Leads chosen for outreach, contacted or rejected before.

    Returns:
        One short reason per broken rule; empty when the lead qualifies.
    """
    found: list[str] = []
    if niches and not lead.niche:
        found.append("niche unknown")
    elif niches and lead.niche and not parse_niches([lead.niche]) & niches:
        found.append(f"niche {lead.niche!r} not allowed")
    if not lead.email:
        found.append("no contact email")
    match = suppressions.reason(lead.email, lead.domain)
    if match is not None:
        found.append(f"{match} is on the suppression list")
    for other in chosen:
        if _same_business(lead, other):
            why = "already contacted" if other.state in CONTACTED_STATES else "same business"
            found.append(f"{why} as lead {other.id} ({other.state.value})")
            break
    return found


def qualify(
    leads: Sequence[LeadRecord], suppressions: SuppressionList, niches: frozenset[str]
) -> list[Qualification]:
    """Applies the rules to every enriched lead, in order.

    Of several enriched leads of one business, only the first that passes qualifies.

    Args:
        leads: Every lead in the store.
        suppressions: The suppression list.
        niches: Allowed niches; empty allows any.

    Returns:
        One decision per lead in state ``enriched``.
    """
    # Contacted leads first, so that they are the reason given.
    chosen = sorted(
        (lead for lead in leads if lead.state not in IDLE_STATES),
        key=lambda lead: lead.state not in CONTACTED_STATES,
    )
    decisions: list[Qualification] = []
    for lead in leads:
        if lead.state is not LeadState.ENRICHED:
            continue
        reasons = problems(lead, niches, suppressions, chosen)
        decisions.append(Qualification(lead, tuple(reasons)))
        if not reasons:
            chosen.append(lead.model_copy(update={"state": LeadState.QUALIFIED}))
    return decisions
