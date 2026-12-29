"""Steps of the outreach pipeline for the pages, on top of `outreel_agent`.

Every rule (allowed moves, suppression list, daily cap, what a message needs) is enforced by
`outreel_agent.store`; the checks here only refuse early, before a site is read or a model is
paid for. Nothing is sent.
"""

from __future__ import annotations

import tempfile
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from outreel_agent.backup import BackupError, back_up
from outreel_agent.costs import reference
from outreel_agent.demo import BRIEF, DemoError, demo_folder, prepare_demo, render_demo
from outreel_agent.drafts import (
    IntroDraft,
    Message,
    Sender,
    draft_intro,
    from_editable,
    render_message,
    to_editable,
)
from outreel_agent.enrich import read_site
from outreel_agent.exporter import export_csv
from outreel_agent.importer import ImportReport, import_csv
from outreel_agent.leads import TRANSITIONS, LeadInput, LeadState
from outreel_agent.outbox import MailSender, build_message
from outreel_agent.qualify import parse_niches, qualify
from outreel_agent.score import score_lead
from outreel_agent.settings import AgentSettings, load_agent_settings
from outreel_agent.store import (
    DraftRecord,
    DraftStatus,
    LeadRecord,
    LeadStore,
    SuppressedLeadError,
    WrongStateError,
)
from outreel_agent.todo import Step, todo
from outreel_agent.triage import (
    BUYING_SIGNALS,
    ReplyCategory,
    clean_reply,
    find_opt_out,
    triage_reply,
)
from outreel_llm import NoProviderAvailable
from outreel_studio.webpage import FetchError, TemporaryFetchError, open_client

from .jobs import Job
from .projects import SCRIPT, Project, starter_script

GROUPS: dict[str, frozenset[LeadState]] = {
    "research": frozenset({LeadState.NEW, LeadState.ENRICHED}),
    "chosen": frozenset({LeadState.QUALIFIED, LeadState.DEMOED}),
    "review": frozenset({LeadState.DRAFTED}),
    "send": frozenset({LeadState.APPROVED}),
    "waiting": frozenset({LeadState.SENT}),
    "replied": frozenset({LeadState.REPLIED}),
    "closed": frozenset(
        {
            LeadState.WON,
            LeadState.LOST,
            LeadState.SKIPPED,
            LeadState.REJECTED,
            LeadState.UNSUBSCRIBED,
        }
    ),
}
"""The pipeline states behind each tab of the lead list."""

MAX_CSV = 10_000_000
"""Largest lead list that is read, in bytes."""


@dataclass(frozen=True)
class SortedReply:
    """What `sort_reply` found.

    Attributes:
        category: What the reply says.
        summary: The reply in one sentence; empty for an opt-out found without a model.
        answer: Suggested answer, or empty.
        urgent: Whether it is a buying signal.
        opted_out: Whether the lead was put on the suppression list.
    """

    category: ReplyCategory
    summary: str = ""
    answer: str = ""
    urgent: bool = False
    opted_out: bool = False


def open_store() -> LeadStore:
    """Opens the lead store named in the settings; the caller closes it."""
    return LeadStore(load_agent_settings().agent_db)


FOLLOW_UP_DAYS = 7
"""Days without a reply after which a sent lead is listed."""


def waiting(store: LeadStore) -> list[Step]:
    """What waits for the operator, most urgent first."""
    now = datetime.now(UTC).replace(tzinfo=None)
    return todo(store, follow_up_days=FOLLOW_UP_DAYS, now=now)


def demo_project(store: LeadStore, lead: LeadRecord) -> Project:
    """The video project in a lead's demo folder; it may not exist yet."""
    return Project(demo_folder(store.path.resolve(), lead), f"lead-{lead.id}", lead.id)


def _refuse_suppressed(store: LeadStore, lead: LeadRecord) -> None:
    """Stops work for a lead that must not be contacted.

    Raises:
        SuppressedLeadError: The lead is on the suppression list.
    """
    if store.is_suppressed(lead):
        raise SuppressedLeadError(f"{lead.name} is on the do-not-contact list.")


def _need(lead: LeadRecord, *states: LeadState) -> None:
    """Checks a lead's state before slow or paid work.

    Raises:
        WrongStateError: The lead is in another state.
    """
    if lead.state not in states:
        wanted = " or ".join(state.value for state in states)
        raise WrongStateError(f"{lead.name} is {lead.state.value}; this needs {wanted}.")


def import_leads(data: bytes, filename: str, columns: Mapping[str, str]) -> ImportReport:
    """Imports an uploaded CSV file.

    Args:
        data: Its content.
        filename: Its name, for messages.
        columns: Header names by field, where they differ from the field's own name.

    Raises:
        ValueError: The file is too large or not a usable lead list.
    """
    if len(data) > MAX_CSV:
        raise ValueError("The file is too large for a lead list.")
    with tempfile.TemporaryDirectory(prefix="outreel-import-") as folder:
        path = Path(folder) / "leads.csv"
        path.write_bytes(data)
        try:
            with open_store() as store:
                return import_csv(path, store, columns)
        except ValueError as exc:
            raise ValueError(str(exc).replace(str(path), filename)) from exc


def leads_csv() -> bytes:
    """Every lead with its state and score as a CSV file for a spreadsheet."""
    with tempfile.TemporaryDirectory(prefix="outreel-export-") as folder:
        path = Path(folder) / "leads.csv"
        with open_store() as store:
            export_csv(store.leads(), store.scores(), path)
        return path.read_bytes()


def backup() -> bytes:
    """A checked copy of the lead store, also while something writes to it.

    Raises:
        ValueError: There is no store yet, or it cannot be copied.
    """
    with tempfile.TemporaryDirectory(prefix="outreel-backup-") as folder:
        copy = Path(folder) / "agent.db"
        try:
            back_up(load_agent_settings().agent_db, copy)
        except BackupError as exc:
            raise ValueError(str(exc)) from exc
        return copy.read_bytes()


def add_lead(name: str, website: str, email: str, niche: str) -> LeadRecord:
    """Adds one lead by hand.

    Raises:
        ValueError: A field is not valid, the website is known already, or the lead is on the
            suppression list.
    """
    try:
        lead = LeadInput.model_validate(
            {"name": name, "website": website, "email": email, "niche": niche}
        )
    except ValidationError as exc:
        first = exc.errors()[0]
        raise ValueError(f"{first['loc'][0]}: {first['msg']}") from exc
    with open_store() as store:
        if store.suppressions().matches(lead.email, lead.domain):
            raise SuppressedLeadError(f"{lead.name} is on the do-not-contact list.")
        return store.add_many([lead], note="added by hand")[0]


def read_sites(job: Job, lead_id: int | None = None) -> None:
    """Reads the public website of one new lead, or of every new one."""
    with open_store() as store, open_client(honour_robots=True) as client:
        leads = store.leads(LeadState.NEW) if lead_id is None else [store.get(lead_id)]
        job.steps = len(leads)
        for number, lead in enumerate(leads, start=1):
            job.step = number
            _need(lead, LeadState.NEW)
            try:
                if store.is_suppressed(lead):
                    raise FetchError("on the suppression list")
                site = read_site(lead.website, lead.domain, client)
            except TemporaryFetchError as exc:
                job.notes.append(f"{lead.name}: {exc}")
            except FetchError as exc:
                store.transition(lead.id, LeadState.SKIPPED, f"not enriched: {exc}")
                job.notes.append(f"{lead.name}: {exc}")
            else:
                store.enrich(lead.id, site)


def apply_rules() -> tuple[int, int]:
    """Applies the lead rules to every enriched lead.

    Returns:
        How many qualified and how many were skipped.
    """
    niches = parse_niches([load_agent_settings().allowed_niches])
    with open_store() as store:
        decisions = store.qualify(lambda leads, listed: qualify(leads, listed, niches))
    skipped = sum(bool(decision.problems) for decision in decisions)
    return len(decisions) - skipped, skipped


def score_leads(job: Job, lead_id: int | None = None) -> None:
    """Scores one qualified lead, or every one without a score, with the model."""
    with open_store() as store:
        if lead_id is None:
            scored = store.scores()
            leads = [
                lead
                for lead in store.leads(LeadState.QUALIFIED)
                if lead.id not in scored and not store.is_suppressed(lead)
            ]
        else:
            leads = [store.get(lead_id)]
            _refuse_suppressed(store, leads[0])
        job.steps = len(leads)
        for number, lead in enumerate(leads, start=1):
            job.step = number
            _need(lead, LeadState.QUALIFIED)
            site = store.enrichment(lead.id)
            if site is None:
                raise WrongStateError(f"The website of {lead.name} was not read yet.")
            result = score_lead(lead, site)
            store.save_score(
                lead.id, score=result.score, reason=result.reason, product=result.product
            )


def make_demo(job: Job, lead_id: int, product: str, *, force: bool = False) -> None:
    """Prepares a lead's demo: brief, photos and script, for review.

    Without a model, the script is made of the site's own words.
    """
    with open_store() as store:
        lead = store.get(lead_id)
        _need(lead, LeadState.QUALIFIED)
        _refuse_suppressed(store, lead)
        site = store.enrichment(lead_id)
        if site is None:
            raise WrongStateError(f"The website of {lead.name} was not read yet.")
        project = demo_project(store, lead)
        with open_client(honour_robots=True) as client:
            try:
                prepare_demo(lead, site, product, project.folder, client, force=force)
            except DemoError as exc:
                if (project.folder / BRIEF).is_file() and not project.product().images:
                    raise ValueError(
                        "No usable photos were found. Add photos by hand, then write the script."
                    ) from exc
                raise
            except NoProviderAvailable:
                if not (project.folder / BRIEF).is_file():
                    raise
                starter_script(project.product()).save(project.folder / SCRIPT)
        job.back = project.url


def render_lead_demo(project: Project) -> None:
    """Renders a lead's reviewed demo and records it."""
    if project.lead_id is None:
        raise ValueError("This video does not belong to a lead.")
    with open_store() as store:
        lead = store.get(project.lead_id)
        _need(lead, LeadState.QUALIFIED, LeadState.DEMOED)
        _refuse_suppressed(store, lead)
        video, name = render_demo(project.folder)
        store.save_demo(lead.id, product=name, video_path=str(video))


def sender(settings: AgentSettings) -> Sender | None:
    """Who signs the messages, or ``None`` while the settings are incomplete."""
    if not settings.sender_name or not settings.sender_address:
        return None
    return Sender(name=settings.sender_name, address=settings.sender_address)


def _draft(lead_id: int, parts: IntroDraft | None) -> DraftRecord:
    """Writes a draft from the operator's sentences, or with the model when there are none."""
    signed = sender(load_agent_settings())
    if signed is None:
        raise ValueError("Set your name and postal address first; Settings shows how.")
    with open_store() as store:
        lead = store.get(lead_id)
        if LeadState.DRAFTED not in TRANSITIONS[lead.state]:
            raise WrongStateError(f"{lead.name} is {lead.state.value}; it cannot get a draft now.")
        _refuse_suppressed(store, lead)
        record = store.demo(lead_id)
        demo = Path(record.video_path) if record is not None else None
        if demo is not None and not demo.is_file():
            raise ValueError("The demo video is missing. Render it again first.")
        if parts is None:
            message = draft_intro(lead, signed, demo, site=store.enrichment(lead_id))
        else:
            message = render_message(lead, parts, signed, has_demo=demo is not None)
        return store.add_draft(
            lead_id,
            subject=message.subject,
            body=message.body,
            demo_path=str(demo) if demo is not None else None,
        )


def draft_with_ai(lead_id: int) -> DraftRecord:
    """Drafts an intro with the model and queues it for review."""
    return _draft(lead_id, None)


def draft_by_hand(lead_id: int, subject: str, opening: str, text: str) -> DraftRecord:
    """Queues an intro in the operator's words, in the same template.

    Args:
        lead_id: The lead.
        subject: Email subject.
        opening: The greeting.
        text: Two or three sentences, one per line.

    Raises:
        ValueError: A part is missing or too long.
    """
    sentences = [line for line in text.splitlines() if line.strip()]
    try:
        parts = IntroDraft(subject=subject, opening_line=opening, sentences=sentences)
    except ValidationError as exc:
        raise ValueError("Write a subject, a greeting and two or three lines of text.") from exc
    return _draft(lead_id, parts)


def pending_draft(store: LeadStore, lead_id: int) -> DraftRecord | None:
    """The draft of a lead that waits for review, if any."""
    drafts = store.drafts(DraftStatus.PENDING)
    return next((draft for draft in drafts if draft.lead_id == lead_id), None)


def save_draft(draft_id: int, subject: str, body: str) -> None:
    """Saves the operator's edit of a pending draft.

    Raises:
        ValueError: The message lost its subject, sender line or opt-out line.
    """
    text = body.replace("\r\n", "\n")
    edited = from_editable(to_editable(Message(subject=" ".join(subject.split()), body=text)))
    with open_store() as store:
        store.edit_draft(draft_id, subject=edited.subject, body=edited.body)


def approved_message(lead_id: int) -> bytes:
    """The approved message of a lead as an ``.eml`` file.

    Raises:
        ValueError: The sender's email address is not set, nothing is approved, the daily cap
            is reached, or the message cannot be written.
    """
    settings = load_agent_settings()
    signed = sender(settings)
    if signed is None or not settings.sender_email:
        raise ValueError("Set your name, address and email first; Settings shows how.")
    mailer = MailSender(name=signed.name, address=signed.address, email=settings.sender_email)
    with open_store() as store:
        items = [item for item in store.approved_drafts() if item.lead.id == lead_id]
        if not items:
            raise ValueError("There is no approved message for this lead.")
        if store.sent_today() >= settings.daily_send_cap:
            raise ValueError("Today's sending limit is reached. Go on after midnight UTC.")
        return build_message(items[-1], mailer).as_bytes()


def sort_reply(lead_id: int, text: str) -> SortedReply:
    """Sorts a pasted reply; an explicit opt-out is honoured at once, without a model.

    Raises:
        ValueError: The text holds nothing the lead wrote.
    """
    reply = clean_reply(text)
    if not reply:
        raise ValueError("Paste the text of the reply.")
    opt_out = find_opt_out(reply)
    with open_store() as store:
        lead = store.get(lead_id)
        if opt_out is not None:
            store.unsubscribe(lead.email or lead.domain, f"reply says {opt_out!r}")
            return SortedReply(ReplyCategory.UNSUBSCRIBE, opted_out=True)
        _need(lead, LeadState.SENT, LeadState.REPLIED)
        _refuse_suppressed(store, lead)
        found = triage_reply(lead, reply)
        if lead.state is LeadState.SENT:
            store.transition(lead_id, LeadState.REPLIED, f"reply sorted: {found.category.label}")
    return SortedReply(
        found.category, found.summary, found.answer, urgent=found.category in BUYING_SIGNALS
    )


def lead_reference(lead_id: int) -> str:
    """What model calls for a lead's demo are recorded with in the ledger."""
    with open_store() as store:
        return reference(store.get(lead_id))
