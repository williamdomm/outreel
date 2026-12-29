"""Start page, settings overview, language and job progress."""

from __future__ import annotations

from datetime import datetime
from itertools import groupby
from typing import Annotated

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import Response

from outreel_agent.settings import load_agent_settings
from outreel_agent.todo import TodoKind
from outreel_llm import LLM, ConfigError
from outreel_llm.ledger import GroupTotals, group, on_day, read, spent, today

from .i18n import LANGUAGES
from .outreach import backup, open_store, sender, waiting
from .projects import ai_ready
from .web import LANGUAGE_COOKIE, Shared, go, page

router = APIRouter()

_LISTS = {
    TodoKind.REPLY: "replied",
    TodoKind.SEND: "send",
    TodoKind.DRAFT: "review",
    TodoKind.DEMO: "chosen",
    TodoKind.FOLLOW_UP: "waiting",
}
"""The tab of the lead list that holds the leads of a kind of work."""

TASKS = {
    "product_brief": "Read a product page",
    "video_script": "Write a video script",
    "lead_score": "Score a lead",
    "outreach_message": "Draft an intro",
    "reply_triage": "Sort a reply",
}
"""The model tasks by their interface text."""


@router.get("/")
def home(request: Request, shared: Shared) -> Response:
    """What waits for the operator, and the latest videos."""
    with open_store() as store:
        steps = waiting(store)
        lead_count = len(store.leads())
    groups = [
        (kind, list(items), _LISTS.get(kind, ""))
        for kind, items in groupby(steps, key=lambda step: step.kind)
    ]
    return page(
        request,
        "home.html",
        groups=groups,
        waiting=len(steps),
        lead_count=lead_count,
        cards=shared.projects.cards()[:6],
        has_ai=ai_ready("video_script"),
        has_sender=sender(load_agent_settings()) is not None,
    )


@router.get("/settings")
def settings_page(request: Request) -> Response:
    """Which models and sender details are set up, and what was spent. Shows no key."""
    providers: list[tuple[str, str, bool]] = []
    routes: list[tuple[str, str]] = []
    cost_today = cost_total = 0.0
    costs: list[GroupTotals] = []
    problem = ""
    try:
        llm = LLM.load()
    except ConfigError as exc:
        problem = str(exc)
    else:
        providers = [
            (name, provider.api_key_env, llm.has_key(name))
            for name, provider in llm.config.providers.items()
        ]
        for task, text in TASKS.items():
            ready = [m.alias for m in llm.config.route(task) if llm.has_key(m.provider)]
            routes.append((text, ready[0] if ready else ""))
        if llm.ledger_path is not None:
            records = read(llm.ledger_path)
            costs = group(records, "task")
            cost_total, cost_today = spent(records), spent(on_day(records, today()))
    agent = load_agent_settings()
    return page(
        request,
        "settings.html",
        providers=providers,
        routes=routes,
        problem=problem,
        cost_today=cost_today,
        cost_total=cost_total,
        costs=[(TASKS.get(row.key, row.key), row.calls, row.cost_usd) for row in costs],
        agent=agent,
        has_leads=agent.agent_db.is_file(),
    )


@router.get("/settings/leads.db")
def download_backup() -> Response:
    """A backup of the lead store, dated today."""
    data = backup()
    name = f"outreel-leads-{datetime.now():%Y-%m-%d}.db"
    headers = {
        "Content-Disposition": f'attachment; filename="{name}"',
        "Cache-Control": "no-store",
    }
    return Response(data, media_type="application/vnd.sqlite3", headers=headers)


@router.post("/language")
def set_language(code: Annotated[str, Form()], back: Annotated[str, Form()] = "/") -> Response:
    """Stores the chosen language."""
    if code not in LANGUAGES:
        raise HTTPException(404)
    response = go(back if back.startswith("/") and not back.startswith(("//", "/\\")) else "/")
    response.set_cookie(LANGUAGE_COOKIE, code, max_age=31_536_000, samesite="strict")
    return response


@router.get("/jobs/{job_id}")
def job_status(request: Request, job_id: str, shared: Shared) -> Response:
    """The progress panel of a job, fetched again while it runs."""
    job = shared.jobs.get(job_id)
    if job is None:
        raise HTTPException(404)
    response = page(request, "_job.html", job=job)
    if not job.active:
        response.headers["X-Outreel-Next"] = job.back
    return response
