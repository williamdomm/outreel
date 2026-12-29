"""Leads: list, import, one lead with its next step, and the do-not-contact list."""

from __future__ import annotations

from datetime import timedelta
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, File, Form, Query, Request, UploadFile
from fastapi.responses import Response

from outreel_agent.costs import cost_by_lead, load_records
from outreel_agent.leads import EMAIL_STATES, LeadState
from outreel_agent.outbox import file_name
from outreel_agent.settings import load_agent_settings
from outreel_agent.stats import funnel
from outreel_agent.store import DraftStatus
from outreel_llm.ledger import today

from . import outreach
from .outreach import GROUPS, open_store
from .projects import SCRIPT, ai_ready
from .web import Shared, T, go, page

router = APIRouter(prefix="/leads")

BULK = "leads"
"""Job key of the steps that work on many leads."""


PER_PAGE = 100
"""Leads on one page of the list."""

ColumnName = Annotated[str, Form(max_length=200)]
PageNumber = Annotated[int, Query(alias="page", ge=1)]


def _key(lead_id: int) -> str:
    return f"lead:{lead_id}"


@router.get("")
def list_leads(
    request: Request, shared: Shared, group: str = "", q: str = "", number: PageNumber = 1
) -> Response:
    """The lead list with its funnel."""
    with open_store() as store:
        leads = store.leads()
        scores = store.scores()
        numbers = funnel(store.histories().values())
    counts = {name: sum(lead.state in states for lead in leads) for name, states in GROUPS.items()}
    shown = [lead for lead in leads if group not in GROUPS or lead.state in GROUPS[group]]
    needle = q.strip().casefold()
    if needle:
        shown = [
            lead
            for lead in shown
            if needle in f"{lead.name} {lead.domain} {lead.email} {lead.niche}".casefold()
        ]
    shown.sort(key=lambda lead: (-(scores[lead.id].score if lead.id in scores else -1), -lead.id))
    pages = max(1, -(-len(shown) // PER_PAGE))
    number = min(number, pages)
    chosen = {"group": group if group in GROUPS else "", "q": q}
    sent, replied = numbers[LeadState.SENT], numbers[LeadState.REPLIED]
    costs = cost_by_lead(load_records() or [], leads)
    return page(
        request,
        "leads.html",
        leads=shown[(number - 1) * PER_PAGE : number * PER_PAGE],
        found=len(shown),
        number=number,
        pages=pages,
        query=urlencode({name: value for name, value in chosen.items() if value}),
        total=len(leads),
        scores=scores,
        counts=counts,
        group=group if group in GROUPS else "",
        q=q,
        sent=sent.entered,
        reply_rate=sent.conversion,
        won=replied.moved_on,
        cost=sum(cost.usd for cost in costs.values()) / len(costs) if costs else None,
        to_read=sum(lead.state is LeadState.NEW for lead in leads),
        to_check=sum(lead.state is LeadState.ENRICHED for lead in leads),
        to_score=sum(lead.state is LeadState.QUALIFIED and lead.id not in scores for lead in leads),
        has_ai=ai_ready("lead_score"),
        job=shared.jobs.latest(BULK),
    )


PERIODS = {"": None, "7": 7, "30": 30, "90": 90}
"""Choices of the numbers page: days back, by their name in the address."""


@router.get("/numbers")
def numbers(request: Request, days: str = "") -> Response:
    """How many leads reached each stage and how they went on."""
    back = PERIODS.get(days)
    since = today() - timedelta(days=back) if back is not None else None
    with open_store() as store:
        rows = list(funnel(store.histories().values(), since).values())
    return page(
        request,
        "numbers.html",
        rows=[row for row in rows if row.entered],
        periods=list(PERIODS),
        days=days if days in PERIODS else "",
        most=max((row.entered for row in rows), default=0),
    )


@router.get("/export.csv")
def export() -> Response:
    """All leads as a CSV file."""
    headers = {
        "Content-Disposition": 'attachment; filename="outreel-leads.csv"',
        "Cache-Control": "no-store",
    }
    return Response(outreach.leads_csv(), media_type="text/csv", headers=headers)


@router.post("/import")
def import_leads(
    t: T,
    file: Annotated[UploadFile, File()],
    name: ColumnName = "",
    website: ColumnName = "",
    email: ColumnName = "",
    niche: ColumnName = "",
) -> Response:
    """Imports a CSV file; the other fields name its columns when they are called differently."""
    named = {"name": name, "website": website, "email": email, "niche": niche}
    columns = {field: header.strip() for field, header in named.items() if header.strip()}
    if not file.filename:
        raise ValueError("Choose a CSV file first.")
    report = outreach.import_leads(file.file.read(outreach.MAX_CSV + 1), file.filename, columns)
    text = t(
        "Added {added}. Left out: {known} already known, {blocked} do-not-contact, {bad} invalid.",
        added=len(report.imported),
        known=len(report.duplicates),
        blocked=len(report.suppressed),
        bad=len(report.invalid),
    )
    lines = [text] + [
        t("Line {line}: {reason}", line=row.line, reason=row.reason) for row in report.invalid[:5]
    ]
    return go("/leads", "\n".join(lines), error=bool(report.invalid))


@router.post("")
def add_lead(
    t: T,
    name: Annotated[str, Form()],
    website: Annotated[str, Form()],
    email: Annotated[str, Form()] = "",
    niche: Annotated[str, Form()] = "",
) -> Response:
    """Adds one lead by hand."""
    lead = outreach.add_lead(name, website, email, niche)
    return go(f"/leads/{lead.id}", t("Lead added."))


@router.post("/read")
def read_all(shared: Shared) -> Response:
    """Reads the website of every new lead."""
    shared.jobs.start(BULK, "Reading websites", "/leads", outreach.read_sites)
    return go("/leads")


@router.post("/check")
def check_all(t: T) -> Response:
    """Applies the lead rules."""
    good, skipped = outreach.apply_rules()
    return go("/leads", t("{good} fit, {skipped} left out.", good=good, skipped=skipped))


@router.post("/score")
def score_all(shared: Shared) -> Response:
    """Scores every qualified lead that has no score."""
    shared.jobs.start(BULK, "Scoring leads", "/leads", outreach.score_leads)
    return go("/leads")


@router.get("/blocked")
def blocked(request: Request) -> Response:
    """The do-not-contact list."""
    with open_store() as store:
        entries = store.list_suppressions()
    return page(request, "blocked.html", entries=entries[::-1])


@router.post("/blocked")
def block(t: T, value: Annotated[str, Form()], reason: Annotated[str, Form()] = "") -> Response:
    """Puts an address or domain on the do-not-contact list."""
    with open_store() as store:
        entry = store.unsubscribe(value, reason.strip() or None).suppression
    return go("/leads/blocked", t("{value} will not be contacted again.", value=entry.value))


def _lead_page(
    request: Request, shared: Shared, lead_id: int, edited: tuple[str, str, str] | None = None
) -> Response:
    """Renders one lead; ``edited`` is a refused edit: subject, body and what is wrong."""
    with open_store() as store:
        lead = store.get(lead_id)
        project = outreach.demo_project(store, lead)
        drafts = [draft for draft in store.drafts() if draft.lead_id == lead_id]
        values = {
            "lead": lead,
            "history": store.history(lead_id)[::-1],
            "site": store.enrichment(lead_id),
            "score": store.scores().get(lead_id),
            "demo": store.demo(lead_id),
            "blocked": store.is_suppressed(lead),
            "sent_today": store.sent_today(),
        }
        others = [step for step in outreach.waiting(store) if step.lead.id != lead_id]
    pending = [draft for draft in drafts if draft.status is DraftStatus.PENDING]
    cost = cost_by_lead(load_records() or [], [lead]).get(lead_id)
    settings = load_agent_settings()
    return page(
        request,
        "lead.html",
        422 if edited else 200,
        **values,
        draft=pending[-1] if pending else None,
        message=drafts[-1] if drafts else None,
        edited=edited,
        others=others,
        project=project if project.exists else None,
        has_script=bool(project.version(SCRIPT)),
        can_edit_email=lead.state in EMAIL_STATES,
        cost=cost.usd if cost else None,
        cap=settings.daily_send_cap,
        has_sender=outreach.sender(settings) is not None,
        has_mailbox=bool(settings.sender_email),
        ai={task: ai_ready(task) for task in ("lead_score", "outreach_message", "reply_triage")},
        job=shared.jobs.latest(_key(lead_id)),
    )


@router.get("/{lead_id}")
def show_lead(request: Request, shared: Shared, lead_id: int) -> Response:
    """One lead: its next step, what is known about it and its history."""
    return _lead_page(request, shared, lead_id)


@router.post("/{lead_id}/read")
def read_one(shared: Shared, lead_id: int) -> Response:
    """Reads the lead's website."""
    url = f"/leads/{lead_id}"
    shared.jobs.start(
        _key(lead_id), "Reading websites", url, lambda job: outreach.read_sites(job, lead_id)
    )
    return go(url)


@router.post("/{lead_id}/score")
def score_one(shared: Shared, lead_id: int) -> Response:
    """Scores the lead."""
    url = f"/leads/{lead_id}"
    shared.jobs.start(
        _key(lead_id), "Scoring leads", url, lambda job: outreach.score_leads(job, lead_id)
    )
    return go(url)


@router.post("/{lead_id}/demo")
def make_demo(
    shared: Shared,
    lead_id: int,
    product: Annotated[str, Form()],
    force: Annotated[bool, Form()] = False,
) -> Response:
    """Prepares the lead's demo video."""
    url = f"/leads/{lead_id}"
    shared.jobs.start(
        _key(lead_id),
        "Preparing the demo",
        url,
        lambda job: outreach.make_demo(job, lead_id, product, force=force),
    )
    return go(url)


@router.post("/{lead_id}/draft")
def draft_with_ai(shared: Shared, lead_id: int) -> Response:
    """Drafts the intro with the model."""
    url = f"/leads/{lead_id}"
    shared.jobs.start(
        _key(lead_id), "Drafting the intro", url, lambda job: outreach.draft_with_ai(lead_id)
    )
    return go(url)


@router.post("/{lead_id}/draft/by-hand")
def draft_by_hand(
    lead_id: int,
    t: T,
    subject: Annotated[str, Form()],
    opening: Annotated[str, Form()],
    text: Annotated[str, Form()],
) -> Response:
    """Queues an intro the operator wrote."""
    outreach.draft_by_hand(lead_id, subject, opening, text)
    return go(f"/leads/{lead_id}", t("Draft saved. Read it once more before you approve it."))


@router.post("/{lead_id}/draft/{draft_id}")
def decide_draft(
    request: Request,
    shared: Shared,
    t: T,
    lead_id: int,
    draft_id: int,
    subject: Annotated[str, Form()],
    body: Annotated[str, Form()],
    then: Annotated[str, Form()] = "save",
    reason: Annotated[str, Form()] = "",
) -> Response:
    """Saves the edited draft, then approves or rejects it if asked to."""
    url = f"/leads/{lead_id}"
    if then == "reject":
        with open_store() as store:
            store.reject_draft(draft_id, reason.strip() or None)
        return go(url, t("Rejected. This lead will not be contacted."))
    try:
        outreach.save_draft(draft_id, subject, body)
    except ValueError as exc:
        return _lead_page(request, shared, lead_id, (subject, body, str(exc)))
    if then != "approve":
        return go(url, t("Saved."))
    with open_store() as store:
        store.approve_draft(draft_id)
    return go(url, t("Approved. Nothing was sent: send it from your own mail app."))


@router.get("/{lead_id}/message.eml")
def message_file(lead_id: int) -> Response:
    """The approved message as a file for the mail app."""
    data = outreach.approved_message(lead_id)
    with open_store() as store:
        name = file_name(store.get(lead_id))
    headers = {"Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"}
    return Response(data, media_type="message/rfc822", headers=headers)


@router.post("/{lead_id}/reply")
def sort_reply(shared: Shared, lead_id: int, reply: Annotated[str, Form()]) -> Response:
    """Sorts a pasted reply; the text itself is not stored."""
    url = f"/leads/{lead_id}"
    shared.jobs.start(
        _key(lead_id), "Reading the reply", url, lambda job: outreach.sort_reply(lead_id, reply)
    )
    return go(url)


@router.post("/{lead_id}/move")
def move(
    lead_id: int, t: T, to: Annotated[LeadState, Form()], note: Annotated[str, Form()] = ""
) -> Response:
    """Records what happened outside: sent, replied, won or lost."""
    text = note.strip() or None
    with open_store() as store:
        if to is LeadState.SENT:
            store.mark_sent(lead_id, cap=load_agent_settings().daily_send_cap, note=text)
        elif to in {LeadState.REPLIED, LeadState.WON, LeadState.LOST}:
            store.transition(lead_id, to, text)
        else:
            raise ValueError("This step cannot be recorded by hand.")
    return go(f"/leads/{lead_id}", t("Recorded."))


@router.post("/{lead_id}/email")
def set_email(lead_id: int, t: T, email: Annotated[str, Form()]) -> Response:
    """Sets or corrects the lead's email address."""
    with open_store() as store:
        store.set_email(lead_id, email)
    return go(f"/leads/{lead_id}", t("Saved."))


@router.post("/{lead_id}/reopen")
def reopen(lead_id: int, t: T, reason: Annotated[str, Form()]) -> Response:
    """Takes a skipped lead back into the pipeline."""
    if not reason.strip():
        raise ValueError("Say why, for the history.")
    with open_store() as store:
        store.reopen(lead_id, reason)
    return go(f"/leads/{lead_id}", t("The lead is back in the list."))


@router.post("/{lead_id}/block")
def block_lead(lead_id: int, t: T) -> Response:
    """Puts the lead on the do-not-contact list."""
    with open_store() as store:
        lead = store.get(lead_id)
        store.unsubscribe(lead.email or lead.domain, "asked by the operator")
    return go(f"/leads/{lead_id}", t("{value} will not be contacted again.", value=lead.name))
