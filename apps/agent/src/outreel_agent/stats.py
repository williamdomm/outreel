"""Funnel numbers from the state history of the leads."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from .leads import TRANSITIONS, LeadState
from .store import HistoryEntry

DROPPED = frozenset({LeadState.SKIPPED, LeadState.REJECTED, LeadState.LOST, LeadState.UNSUBSCRIBED})
"""States that take a lead out of the funnel."""


@dataclass
class StateStats:
    """How the leads that entered one state went on.

    Attributes:
        state: The state.
        entered: Leads that entered it in the period.
        moved_on: Those that later moved to the next stage (any state not in `DROPPED`).
        dropped: Those that later left the funnel from here.
    """

    state: LeadState
    entered: int = 0
    moved_on: int = 0
    dropped: int = 0

    @property
    def waiting(self) -> int:
        """Leads that entered the state in the period and are still in it."""
        return self.entered - self.moved_on - self.dropped

    @property
    def conversion(self) -> float | None:
        """Share that moved on; ``None`` for a final state or one nobody entered."""
        if not self.entered or not TRANSITIONS[self.state]:
            return None
        return self.moved_on / self.entered


def funnel(
    histories: Iterable[Sequence[HistoryEntry]], since: date | None = None
) -> dict[LeadState, StateStats]:
    """Counts, per state, the leads that entered it and how they went on.

    A lead counts once per state: one that was skipped and reopened entered the same state
    twice, and its last entry says how it went on. A move out of a state is counted with the
    entry into it, whenever it happened, so no share is above 100 %.

    Args:
        histories: The history of each lead, oldest entry first.
        since: Only entries into a state on or after this UTC day; all when ``None``.

    Returns:
        The numbers of every state, in pipeline order.
    """
    stats = {state: StateStats(state) for state in LeadState}
    for history in histories:
        # An entry that keeps the state records another change, such as a new email address.
        moves = [entry for entry in history if entry.from_state is not entry.to_state]
        next_states: dict[LeadState, LeadState | None] = {}
        for index, entry in enumerate(moves):
            if since is None or entry.at.date() >= since:
                after = moves[index + 1].to_state if index + 1 < len(moves) else None
                next_states[entry.to_state] = after
        for state, after in next_states.items():
            row = stats[state]
            row.entered += 1
            if after in DROPPED:
                row.dropped += 1
            elif after is not None:
                row.moved_on += 1
    return stats
