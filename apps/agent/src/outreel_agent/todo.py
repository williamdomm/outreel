"""What the operator should do next, lead by lead, with the command for it.

Only reads the lead store and looks for demo files; it changes nothing and contacts nobody.
Leads that wait for a pipeline command (`enrich`, `qualify`, `score`, `demo`) are not listed.
"""

from __future__ import annotations

import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from pathlib import Path

from .demo import SCRIPT, demo_folder
from .leads import LeadState
from .store import UNSUBSCRIBE_FROM, DraftStatus, HistoryEntry, LeadRecord, LeadStore

OUTBOX = "data/outbox"
"""Folder named in the ``export`` command; any other works too."""


class TodoKind(StrEnum):
    """What a step is about, in the order it is listed: the most urgent first."""

    STOP = "Opt-outs to honour"
    REPLY = "Replies to answer"
    SEND = "Approved messages to send"
    DRAFT = "Drafts to review"
    DEMO = "Demos to review"
    FOLLOW_UP = "Sent, no reply yet"


@dataclass(frozen=True)
class Step:
    """One thing to do for a lead.

    Attributes:
        kind: What it is about.
        lead: The lead.
        why: The situation, in a few words.
        commands: Arguments of the ``outreel-agent`` commands for it, in the order to run
            them; the last ones may be alternatives.
    """

    kind: TodoKind
    lead: LeadRecord
    why: str
    commands: tuple[str, ...]


def _days_in_state(history: Sequence[HistoryEntry], state: LeadState, now: datetime) -> int:
    """Whole days since the lead last moved to ``state``."""
    entered = [e.at for e in history if e.to_state is state and e.from_state is not state]
    return (now - entered[-1]) // timedelta(days=1) if entered else 0


def _ago(days: int) -> str:
    """``days`` in words, e.g. ``"3 days ago"``."""
    return "today" if days < 1 else f"{days} day{'' if days == 1 else 's'} ago"


def _demo_step(store: LeadStore, lead: LeadRecord) -> Step | None:
    """The step for a lead whose demo script or video waits for the operator, if any."""
    number = lead.id
    if lead.state is LeadState.DEMOED:
        demo = store.demo(number)
        if demo is None:
            return None
        if not Path(demo.video_path).is_file():
            why = f"the video is missing: {demo.video_path}"
            return Step(TodoKind.DEMO, lead, why, (f"demo {number} --render",))
        return Step(TodoKind.DEMO, lead, f"watch {demo.video_path}", (f"draft {number}",))
    folder = demo_folder(store.path.resolve(), lead)
    if not (folder / SCRIPT).is_file():
        return None
    why = f"check the brief, photos and script in {folder}"
    return Step(TodoKind.DEMO, lead, why, (f"demo {number} --render",))


def todo(store: LeadStore, *, follow_up_days: int, now: datetime) -> list[Step]:
    """Lists what waits for the operator.

    Args:
        store: The lead store; it is only read.
        follow_up_days: Days without a reply after which a sent lead is listed.
        now: The current time, UTC without a time zone.

    Returns:
        The steps by `TodoKind`, oldest lead first within each.
    """
    drafts = {draft.lead_id: draft for draft in store.drafts(DraftStatus.PENDING)}
    histories = store.histories()
    suppressions = store.suppressions()
    steps: list[Step] = []
    commands: tuple[str, ...]
    for lead in store.leads():
        number = lead.id
        listed = suppressions.reason(lead.email, lead.domain)
        if listed is not None:
            if lead.state in UNSUBSCRIBE_FROM:
                why = f"{lead.state.value}, but {listed} is on the suppression list"
                command = f"unsubscribe {shlex.quote(listed)}"
                steps.append(Step(TodoKind.STOP, lead, why, (command,)))
            elif lead.state is LeadState.DRAFTED and number in drafts:
                why = f"draft {drafts[number].id}, but {listed} is on the suppression list"
                steps.append(Step(TodoKind.STOP, lead, why, (f"reject {drafts[number].id}",)))
            continue
        history = histories.get(number, [])
        match lead.state:
            case LeadState.REPLIED:
                why = f"replied {_ago(_days_in_state(history, lead.state, now))}"
                commands = (f"triage {number} -", f"won {number}", f"lost {number}")
                steps.append(Step(TodoKind.REPLY, lead, why, commands))
            case LeadState.APPROVED if lead.email is None:
                commands = (f"leads set-email {number} ADDRESS", f"mark-sent {number}")
                steps.append(Step(TodoKind.SEND, lead, "no email address", commands))
            case LeadState.APPROVED:
                commands = (f"export {OUTBOX}", f"mark-sent {number}")
                steps.append(Step(TodoKind.SEND, lead, f"to {lead.email}", commands))
            case LeadState.DRAFTED if number in drafts:
                draft = drafts[number]
                commands = ("review", *(f"{do} {draft.id}" for do in ("approve", "edit", "reject")))
                steps.append(Step(TodoKind.DRAFT, lead, f"draft {draft.id}", commands))
            case LeadState.QUALIFIED | LeadState.DEMOED:
                step = _demo_step(store, lead)
                if step is not None:
                    steps.append(step)
            case LeadState.SENT:
                days = _days_in_state(history, lead.state, now)
                if days >= follow_up_days:
                    commands = (f"mark-replied {number}", f"lost {number}")
                    steps.append(Step(TodoKind.FOLLOW_UP, lead, f"sent {_ago(days)}", commands))
    order = list(TodoKind)
    return sorted(steps, key=lambda step: order.index(step.kind))
