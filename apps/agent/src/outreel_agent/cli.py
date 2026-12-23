"""Command line: ``outreel-agent leads``, the draft review queue and the suppression list.

``enrich`` reads the public website of new leads and ``qualify`` applies the lead rules;
``score`` ranks the qualified ones with the LLM and ``demo`` makes a sample video for one.
``draft``, ``review``, ``approve``, ``reject`` and ``edit`` write intro messages and let the
operator decide on each one; ``export`` writes the approved ones as ``.eml`` files for the
operator to send, and ``mark-sent``, ``mark-replied``, ``won`` and ``lost`` record what
happened then; ``triage`` sorts a pasted reply. ``todo`` lists what waits for the
operator. ``unsubscribe`` and ``suppressions list`` keep the addresses and domains that are
never contacted. ``backup`` copies the lead store. Nothing is sent from here.

Results go to stdout; progress and diagnostics are log records on stderr.
"""

from __future__ import annotations

import importlib.metadata
import logging
import shlex
import sys
from collections.abc import Iterable
from datetime import UTC, datetime
from enum import StrEnum
from itertools import groupby
from pathlib import Path
from typing import Annotated

import click
import typer
from pydantic import ValidationError
from rich.console import Console
from rich.table import Table
from rich.text import Text

from outreel_llm import ConfigError, LLMError, LogLevel, configure_logging, echo_error
from outreel_llm.settings import SettingsError, load_settings
from outreel_studio.webpage import FetchError, TemporaryFetchError, open_client

from .backup import BackupError, back_up
from .costs import cost_by_lead, lead_line, load_records, summary_line
from .demo import DemoError, demo_folder, prepare_demo, render_demo
from .drafts import Message, Sender, draft_intro, from_editable, to_editable
from .enrich import read_site
from .evals.command import eval_cmd
from .exporter import export_csv
from .importer import FIELDS, CsvFormatError, import_csv
from .leads import TRANSITIONS, LeadState
from .outbox import (
    ExportError,
    MailSender,
    addressed_elsewhere,
    build_message,
    file_name,
    write_message,
)
from .qualify import parse_niches, qualify
from .score import score_lead
from .settings import load_agent_settings
from .stats import funnel
from .store import (
    AddressInUseError,
    DraftNotFoundError,
    DraftNotPendingError,
    DraftRecord,
    DraftStatus,
    DuplicateLeadError,
    EnrichmentRecord,
    InvalidTransitionError,
    LeadNotFoundError,
    LeadRecord,
    LeadStore,
    ScoreRecord,
    SendCapError,
    StoreBusyError,
    SuppressedLeadError,
    WrongStateError,
)
from .todo import todo
from .triage import BUYING_SIGNALS, ReplyCategory, clean_reply, find_opt_out, triage_reply

logger = logging.getLogger(__name__)

MAX_REPLY_BYTES = 200_000
"""Largest pasted reply that ``triage`` reads."""

app = typer.Typer(
    name="outreel-agent",
    help="Outreach pipeline: lead store, intro drafts and their review queue.",
    no_args_is_help=True,
    add_completion=False,
)
leads_app = typer.Typer(
    help="Import, list and inspect leads.", no_args_is_help=True, add_completion=False
)
app.add_typer(leads_app, name="leads")
suppressions_app = typer.Typer(
    help="Inspect the suppression list.", no_args_is_help=True, add_completion=False
)
app.add_typer(suppressions_app, name="suppressions")
app.command("eval")(eval_cmd)

_TIME = "%Y-%m-%d %H:%M"


def _show_version(value: bool) -> None:
    """Prints ``outreel-agent X.Y.Z`` and exits when ``--version`` is given.

    Runs eagerly, before settings are loaded, so it works without a valid setup.

    Args:
        value: Whether ``--version`` was passed.

    Raises:
        typer.Exit: Always (status 0) when ``value`` is true.
    """
    if value:
        typer.echo(f"outreel-agent {importlib.metadata.version('outreel-agent')}")
        raise typer.Exit(0)


@app.callback()
def _main(
    ctx: typer.Context,
    log_level: Annotated[
        LogLevel | None,
        typer.Option(
            "--log-level",
            "-v",
            help="Logging level, in any letter case (default: $OUTREEL_LOG_LEVEL or INFO).",
            show_default=False,
            case_sensitive=False,
        ),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option(
            "--db",
            help="Lead store file (default: $OUTREEL_AGENT_DB or data/agent.db).",
            show_default=False,
            dir_okay=False,
        ),
    ] = None,
    version: Annotated[
        bool,
        typer.Option(
            "--version",
            help="Show the version and exit.",
            callback=_show_version,
            is_eager=True,
        ),
    ] = False,
) -> None:
    """Outreach pipeline: lead store, intro drafts and their review queue."""
    try:
        settings = load_settings()
        agent_settings = load_agent_settings()
    except SettingsError as e:
        echo_error(str(e), logger)
        raise typer.Exit(code=1) from e
    configure_logging(log_level or settings.log_level, settings.log_format)
    ctx.obj = db if db is not None else agent_settings.agent_db


def _fail(message: str, safe_message: str | None = None) -> typer.Exit:
    """Prints ``message`` to stderr and returns the exit to raise (status 1).

    ``safe_message`` replaces it in JSON logs, when it quotes data they must not hold.
    """
    echo_error(message, logger, safe_message=safe_message)
    return typer.Exit(code=1)


def _store(ctx: typer.Context) -> LeadStore:
    """Opens the lead store chosen by ``--db`` or the settings.

    Raises:
        typer.Exit: Another command held the store's write lock too long (status 1).
    """
    path: Path = ctx.find_root().obj
    try:
        return LeadStore(path)
    except StoreBusyError as exc:
        raise _fail(str(exc)) from exc


def _column_mapping(values: list[str]) -> dict[str, str]:
    """Reads ``--map FIELD=HEADER`` values.

    Raises:
        typer.BadParameter: One is not of that form, or names an unknown field or one twice
            (status 2).
    """
    mapping: dict[str, str] = {}
    for value in values:
        name, _, header = (part.strip() for part in value.partition("="))
        name = name.lower()
        if name not in FIELDS or not header:
            raise typer.BadParameter(
                f"{value!r} is not FIELD=HEADER with FIELD one of {', '.join(FIELDS)}.",
                param_hint="--map",
            )
        if name in mapping:
            raise typer.BadParameter(f"{name} is mapped twice.", param_hint="--map")
        mapping[name] = header
    return mapping


@leads_app.command("import")
def import_cmd(
    ctx: typer.Context,
    csv_file: Annotated[
        Path,
        typer.Argument(
            help="CSV with name and website columns; email and niche optional.",
            show_default=False,
        ),
    ],
    column_map: Annotated[
        list[str] | None,
        typer.Option(
            "--map",
            metavar="FIELD=HEADER",
            help="Read a field from the column with this header, e.g. --map website=URL; "
            "repeat it per field (name, website, email, niche).",
            show_default=False,
        ),
    ] = None,
) -> None:
    """Import leads from a CSV file, skipping invalid, suppressed and known-domain rows.

    For an export with other headers, name them with --map. Other columns are not stored.
    """
    mapping = _column_mapping(column_map or [])
    with _store(ctx) as store:
        try:
            report = import_csv(csv_file, store, mapping)
        except CsvFormatError as exc:
            raise _fail(str(exc), exc.safe_message) from exc
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
        except DuplicateLeadError as exc:
            raise _fail(
                f"Nothing imported: {exc} Run the import again to skip leads already stored."
            ) from exc
    for problem in report.invalid:
        logger.warning(
            "Line %d invalid: %s",
            problem.line,
            problem.reason,
            extra={"safe_message": f"Line {problem.line} invalid"},  # the reason quotes the cell
        )
    for problem in report.duplicates:
        logger.info("Line %d duplicate: %s", problem.line, problem.reason)
    for problem in report.suppressed:
        logger.info("Line %d suppressed: %s", problem.line, problem.reason)
    typer.echo(
        f"Imported {len(report.imported)}, duplicates {len(report.duplicates)}, "
        f"suppressed {len(report.suppressed)}, invalid {len(report.invalid)}."
    )


class LeadSort(StrEnum):
    """Order of ``leads list``."""

    ID = "id"
    SCORE = "score"


@leads_app.command("list")
def list_cmd(
    ctx: typer.Context,
    state: Annotated[
        LeadState | None,
        typer.Option("--state", help="Only leads in this state.", show_default=False),
    ] = None,
    sort: Annotated[
        LeadSort,
        typer.Option("--sort", help="id: oldest first; score: best first, unscored leads last."),
    ] = LeadSort.ID,
) -> None:
    """Print leads as a table, oldest or best score first."""
    with _store(ctx) as store:
        try:
            leads = store.leads(state)
            scores = store.scores()
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
    if sort is LeadSort.SCORE:
        leads.sort(
            key=lambda lead: scores[lead.id].score if lead.id in scores else -1, reverse=True
        )
    table = Table("ID", "Name", "Domain", "Email", "Niche", "State", "Score", "Added (UTC)")
    for lead in leads:
        table.add_row(
            str(lead.id),
            Text(lead.name),
            Text(lead.domain),
            Text(lead.email or ""),
            Text(lead.niche or ""),
            lead.state.value,
            str(scores[lead.id].score) if lead.id in scores else "",
            lead.created_at.strftime(_TIME),
        )
    Console().print(table)
    typer.echo(f"{len(leads)} lead{'' if len(leads) == 1 else 's'}.")


@leads_app.command("export")
def leads_export_cmd(
    ctx: typer.Context,
    csv_file: Annotated[
        Path, typer.Argument(help="CSV file to write.", dir_okay=False, show_default=False)
    ],
    force: Annotated[bool, typer.Option("--force", help="Replace an existing file.")] = False,
) -> None:
    """Write every lead to a CSV file: business data, state and score, oldest first.

    A cell that a spreadsheet would run as a formula gets an apostrophe in front.
    """
    if csv_file.exists() and not force:
        raise _fail(f"{csv_file} already exists; use --force to replace it.")
    with _store(ctx) as store:
        try:
            leads = store.leads()
            export_csv(leads, store.scores(), csv_file)
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
        except OSError as exc:
            raise _fail(f"Cannot write {csv_file}: {exc.strerror or exc}.") from exc
    typer.echo(f"Wrote {_count(len(leads), 'lead')} to {csv_file}")


def _print_site(site: EnrichmentRecord) -> None:
    """Prints what a lead's website says, one line per field and product."""
    typer.echo(f"Site read (UTC): {site.fetched_at.strftime(_TIME)}, {site.url}")
    typer.echo(f"Site title: {site.title or '-'}")
    typer.echo(f"Site description: {site.description or '-'}")
    typer.echo(f"Site photos: {len(site.image_urls)}")
    for product in site.products:
        details = ", ".join(part for part in (product.brand, product.price) if part)
        typer.echo(f"Product: {product.name}" + (f" ({details})" if details else ""))


@leads_app.command("show")
def show_cmd(
    ctx: typer.Context,
    lead_id: Annotated[int, typer.Argument(help="Lead id from `leads list`.", show_default=False)],
) -> None:
    """Print one lead, what its LLM calls cost and its full state history."""
    with _store(ctx) as store:
        try:
            lead = store.get(lead_id)
            history = store.history(lead_id)
            site = store.enrichment(lead_id)
            score = store.scores().get(lead_id)
            demo = store.demo(lead_id)
        except (LeadNotFoundError, StoreBusyError) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Lead {lead.id}: {lead.name}")
    typer.echo(f"Website: {lead.website}")
    typer.echo(f"Domain: {lead.domain}")
    typer.echo(f"Email: {lead.email or '-'}")
    typer.echo(f"Niche: {lead.niche or '-'}")
    typer.echo(f"State: {lead.state.value}")
    if site is not None:
        _print_site(site)
    if score is not None:
        typer.echo(f"Score: {score.score} ({score.reason})")
        typer.echo(f"Product to demo: {score.product or '-'}")
    if demo is not None:
        typer.echo(f"Demo: {demo.video_path} ({demo.product})")
    records = load_records()
    if records is not None:
        typer.echo(lead_line(cost_by_lead(records, [lead]).get(lead.id)))
    table = Table("When (UTC)", "From", "To", "Note")
    for entry in history:
        table.add_row(
            entry.at.strftime(_TIME),
            entry.from_state.value if entry.from_state else "-",
            entry.to_state.value,
            Text(entry.note or ""),
        )
    Console().print(table)


@leads_app.command("set-email")
def set_email_cmd(
    ctx: typer.Context,
    lead_id: Annotated[int, typer.Argument(help="Lead id from `leads list`.", show_default=False)],
    email: Annotated[
        str, typer.Argument(help="Business address the lead publishes itself.", show_default=False)
    ],
) -> None:
    """Set or correct a lead's email address by hand; its state stays.

    Works until its message is sent. The history keeps the old and the new address. Refused
    for a lead on the suppression list and, once the lead is qualified, for the address of
    another lead that was chosen, contacted or rejected. Nothing is sent.
    """
    with _store(ctx) as store:
        try:
            lead = store.set_email(lead_id, email)
        except (
            AddressInUseError,
            LeadNotFoundError,
            StoreBusyError,
            SuppressedLeadError,
            WrongStateError,
        ) as exc:
            raise _fail(str(exc)) from exc
        except ValueError as exc:
            raise _fail(f"Not changed: {exc}") from exc
    typer.echo(f"Lead {lead.id} ({lead.name}): email is now {lead.email}.")


@leads_app.command("reopen")
def reopen_cmd(
    ctx: typer.Context,
    lead_id: Annotated[int, typer.Argument(help="Lead id from `leads list`.", show_default=False)],
    reason: Annotated[
        str, typer.Option("--reason", help="Why, kept in the lead's history.", show_default=False)
    ],
) -> None:
    """Take a skipped lead back to where it was skipped: new or enriched.

    A lead on the suppression list is refused, and rejected, won, lost and unsubscribed leads
    stay as they are. `qualify` applies its rules again.
    """
    if not reason.strip():
        raise typer.BadParameter("must not be blank.", param_hint="--reason")
    with _store(ctx) as store:
        try:
            lead = store.reopen(lead_id, reason)
        except (LeadNotFoundError, StoreBusyError, SuppressedLeadError, WrongStateError) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Lead {lead.id} ({lead.name}) is {lead.state.value} again.")


def _count(number: int, noun: str) -> str:
    """``number`` and ``noun``, with a plural ``s`` unless it is one."""
    return f"{number} {noun}{'' if number == 1 else 's'}"


def _one_or_all(lead_id: int | None, all_leads: bool, option: str) -> None:
    """Checks that a command got either a lead id or its ``--all...`` option.

    Raises:
        typer.BadParameter: Both or neither were given (status 2).
    """
    if (lead_id is None) is not all_leads:
        raise typer.BadParameter(f"give either a lead id or {option}.", param_hint="LEAD_ID")


@app.command("enrich")
def enrich_cmd(
    ctx: typer.Context,
    lead_id: Annotated[
        int | None,
        typer.Argument(help="Lead id from `leads list`.", show_default=False),
    ] = None,
    all_new: Annotated[bool, typer.Option("--all-new", help="Every lead in state new.")] = False,
    skip_unreachable: Annotated[
        bool,
        typer.Option(
            "--skip-unreachable",
            help="Also skip leads whose site cannot be reached now (default: they stay new).",
        ),
    ] = False,
) -> None:
    """Read the public website of new leads: products, photos and a business mailbox.

    robots.txt is honoured. The lead moves to enriched, or to skipped with the reason (page
    refused, missing or not HTML, or the lead is suppressed). A site that cannot be reached
    now leaves the lead new. Nothing is sent.
    """
    _one_or_all(lead_id, all_new, "--all-new")
    counts = {"enriched": 0, "skipped": 0, "unreachable": 0}
    with _store(ctx) as store:
        try:
            if lead_id is None:
                leads = store.leads(LeadState.NEW)
            else:
                leads = [store.get(lead_id)]
                if leads[0].state is not LeadState.NEW:
                    raise _fail(
                        f"Lead {lead_id} is {leads[0].state.value}; only new leads can be enriched."
                    )
            suppressions = store.suppressions()
            with open_client(honour_robots=True) as client:
                for lead in leads:
                    match = suppressions.reason(lead.email, lead.domain)
                    try:
                        if match is not None:
                            raise FetchError(f"{match} is on the suppression list")
                        site = read_site(lead.website, lead.domain, client)
                    except FetchError as exc:
                        temporary = isinstance(exc, TemporaryFetchError) and not skip_unreachable
                        counts["unreachable" if temporary else "skipped"] += 1
                        if not temporary:
                            store.transition(lead.id, LeadState.SKIPPED, f"not enriched: {exc}")
                        status = "unreachable, still new" if temporary else "skipped"
                        typer.echo(f"Lead {lead.id} ({lead.name}) {status}: {exc}")
                        continue
                    updated = store.enrich(lead.id, site)
                    counts["enriched"] += 1
                    typer.echo(
                        f"Lead {lead.id} ({lead.name}) enriched: "
                        f"{_count(len(site.products), 'product')}, "
                        f"{_count(len(site.image_urls), 'photo')}, "
                        f"email {updated.email or 'not found'}"
                    )
        except (LeadNotFoundError, InvalidTransitionError, StoreBusyError) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(
        f"Enriched {counts['enriched']}, skipped {counts['skipped']}, "
        f"unreachable {counts['unreachable']}."
    )
    if counts["unreachable"]:
        raise typer.Exit(code=1)


@app.command("qualify")
def qualify_cmd(
    ctx: typer.Context,
    niche: Annotated[
        list[str] | None,
        typer.Option(
            "--niche",
            help="Allowed niche; repeat it or separate several with commas "
            "(default: $OUTREEL_ALLOWED_NICHES, else any niche).",
            show_default=False,
        ),
    ] = None,
    dry_run: Annotated[
        bool, typer.Option("--dry-run", help="Print the decisions without changing any lead.")
    ] = False,
) -> None:
    """Apply the lead rules to every enriched lead.

    A lead needs an email address and an allowed niche, must not be on the suppression list,
    and its business must not have been contacted, chosen or rejected as another lead. It
    moves to qualified, or to skipped with the reasons. No LLM is called.
    """
    niches = parse_niches(niche if niche is not None else [load_agent_settings().allowed_niches])
    if niche is not None and not niches:
        raise typer.BadParameter("must name a niche.", param_hint="--niche")
    with _store(ctx) as store:
        try:
            decisions = store.qualify(
                lambda leads, suppressions: qualify(leads, suppressions, niches), dry_run=dry_run
            )
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
    for decision in decisions:
        outcome = f"skipped: {'; '.join(decision.problems)}" if decision.problems else "qualified"
        typer.echo(f"Lead {decision.lead.id} ({decision.lead.name}) {outcome}")
    skipped = sum(bool(decision.problems) for decision in decisions)
    typer.echo(
        f"Qualified {len(decisions) - skipped}, skipped {skipped}."
        + (" Dry run: nothing was changed." if dry_run else "")
    )


def _score_one(store: LeadStore, lead: LeadRecord) -> ScoreRecord:
    """Scores one lead with the LLM and saves the result.

    Raises:
        ConfigError, LLMError: The LLM call failed.
        WrongStateError: The lead was not enriched, or is no longer qualified.
    """
    site = store.enrichment(lead.id)
    if site is None:
        raise WrongStateError(f"Lead {lead.id} has no website data to score.")
    result = score_lead(lead, site)
    return store.save_score(
        lead.id, score=result.score, reason=result.reason, product=result.product
    )


@app.command("score")
def score_cmd(
    ctx: typer.Context,
    lead_id: Annotated[
        int | None,
        typer.Argument(
            help="Lead id from `leads list`; scored again if it has a score.", show_default=False
        ),
    ] = None,
    all_leads: Annotated[
        bool, typer.Option("--all", help="Every qualified lead that has no score yet.")
    ] = False,
) -> None:
    """Score qualified leads with the LLM set for lead_score and pick the product to demo.

    The model sees only the stored data, without the email address. The lead stays qualified.
    A failed LLM call stops the command; scores made before it are kept.
    """
    _one_or_all(lead_id, all_leads, "--all")
    with _store(ctx) as store:
        try:
            if lead_id is None:
                scored = store.scores()
                leads = [lead for lead in store.leads(LeadState.QUALIFIED) if lead.id not in scored]
            else:
                leads = [store.get(lead_id)]
                if leads[0].state is not LeadState.QUALIFIED:
                    raise _fail(
                        f"Lead {lead_id} is {leads[0].state.value}; "
                        "only qualified leads can be scored."
                    )
            suppressions = store.suppressions()
            done = 0
            for lead in leads:
                match = suppressions.reason(lead.email, lead.domain)
                if match is not None:
                    message = f"Lead {lead.id} is suppressed ({match} is on the suppression list)"
                    if lead_id is not None:
                        raise _fail(f"{message}; it must not be contacted.")
                    logger.info("%s; not scored", message)
                    continue
                try:
                    score = _score_one(store, lead)
                except (ConfigError, LLMError) as exc:
                    raise _fail(f"Could not score lead {lead.id}: {exc}") from exc
                done += 1
                typer.echo(f"Lead {lead.id} ({lead.name}): {score.score}/100, {score.reason}")
                typer.echo(f"Product to demo: {score.product or '-'}")
        except (LeadNotFoundError, StoreBusyError, WrongStateError) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Scored {_count(done, 'lead')}.")


DraftId = Annotated[int, typer.Argument(help="Draft id from `review`.", show_default=False)]


def _sender() -> Sender:
    """The sender from the settings.

    Raises:
        typer.Exit: ``OUTREEL_SENDER_NAME`` or ``OUTREEL_SENDER_ADDRESS`` is missing or
            invalid (status 1).
    """
    settings = load_agent_settings()
    if not settings.sender_name or not settings.sender_address:
        raise _fail(
            "Set OUTREEL_SENDER_NAME and OUTREEL_SENDER_ADDRESS (postal address, one line) "
            "in the environment or .env: every intro carries a real sender."
        )
    try:
        return Sender(name=settings.sender_name, address=settings.sender_address)
    except ValidationError as exc:
        raise _fail(f"Invalid sender settings: {exc}") from exc


def _refuse_suppressed(store: LeadStore, lead: LeadRecord) -> None:
    """Checks a lead against the suppression list before any work is done for it.

    Raises:
        SuppressedLeadError: The lead must not be contacted.
    """
    match = store.suppressions().reason(lead.email, lead.domain)
    if match is not None:
        raise SuppressedLeadError(
            f"Lead {lead.id} is suppressed ({match} is on the suppression list); "
            "it must not be contacted."
        )


def _stored_demo(store: LeadStore, lead: LeadRecord) -> Path | None:
    """The video that ``demo --render`` made for a lead, or ``None``.

    Raises:
        typer.Exit: The video no longer exists (status 1).
    """
    record = store.demo(lead.id)
    if record is None:
        return None
    path = Path(record.video_path)
    if not path.is_file():
        raise _fail(
            f"The demo of lead {lead.id} is missing ({path}); render it again with "
            f"`outreel-agent demo {lead.id} --render` or pass --demo."
        )
    return path


@app.command("demo")
def demo_cmd(
    ctx: typer.Context,
    lead_id: Annotated[int, typer.Argument(help="Lead id from `leads list`.", show_default=False)],
    product: Annotated[
        str | None,
        typer.Option(
            "--product",
            help="Product to show, as named on the lead's site (default: the one `score` picked).",
            show_default=False,
        ),
    ] = None,
    force: Annotated[
        bool,
        typer.Option("--force", help="Start over: replace the brief, photos and script."),
    ] = False,
    render: Annotated[
        bool,
        typer.Option("--render", help="Render the script you have reviewed; lead -> demoed."),
    ] = False,
) -> None:
    """Make a sample video of a lead's own product, for that lead only.

    The first run writes product.json, photos and script.json (LLM task video_script) to
    demos/<domain>/ next to the lead store and stops: review and edit them. Then --render
    renders them and moves the lead from qualified to demoed. Nothing is published or sent.
    """
    if render and (product is not None or force):
        raise typer.BadParameter("cannot be used with --product or --force.", param_hint="--render")
    with _store(ctx) as store:
        try:
            lead = store.get(lead_id)
            allowed = {LeadState.QUALIFIED, LeadState.DEMOED} if render else {LeadState.QUALIFIED}
            if lead.state not in allowed:
                raise _fail(
                    f"Lead {lead_id} is {lead.state.value}; only qualified leads get a demo."
                )
            _refuse_suppressed(store, lead)
            folder = demo_folder(store.path.resolve(), lead)
            if render:
                video, name = render_demo(folder)
                store.save_demo(lead_id, product=name, video_path=str(video))
                typer.echo(f"Video: {video}")
                typer.echo(f"Lead {lead_id} is demoed. Next: outreel-agent draft {lead_id}")
                return
            site = store.enrichment(lead_id)
            if site is None:
                raise _fail(f"Lead {lead_id} has no website data to build a demo from.")
            score = store.scores().get(lead_id)
            if product is None and score is None:
                raise _fail(
                    f"Lead {lead_id} has no score; run `outreel-agent score {lead_id}` "
                    "or name a product with --product."
                )
            if product is None:
                product = score.product if score is not None else ""
            elif not force and (folder / "product.json").exists():
                raise _fail(f"{folder} already has a product.json; use --force with --product.")
            with open_client(honour_robots=True) as client:
                brief, script = prepare_demo(lead, site, product, folder, client, force=force)
        except (
            ConfigError,
            DemoError,
            InvalidTransitionError,
            LLMError,
            LeadNotFoundError,
            StoreBusyError,
            SuppressedLeadError,
        ) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Brief: {brief}")
    typer.echo(f"Script: {script}")
    typer.echo(f"Review both files, then: outreel-agent demo {lead_id} --render")


@app.command("draft")
def draft_cmd(
    ctx: typer.Context,
    lead_id: Annotated[int, typer.Argument(help="Lead id from `leads list`.", show_default=False)],
    demo: Annotated[
        Path | None,
        typer.Option(
            "--demo",
            help="Demo video made for this lead, to attach when the draft is sent "
            "(default: the one made by `demo`, if any).",
            exists=True,
            dir_okay=False,
            show_default=False,
        ),
    ] = None,
) -> None:
    """Draft an intro with the LLM set for outreach_message and queue it for review.

    The model sees the stored lead and, once enriched, its page description and products, but
    not the email address. The lead must be new or demoed; it moves to drafted. Nothing is sent.
    """
    sender = _sender()
    with _store(ctx) as store:
        try:
            lead = store.get(lead_id)
        except (LeadNotFoundError, StoreBusyError) as exc:
            raise _fail(str(exc)) from exc
        if LeadState.DRAFTED not in TRANSITIONS[lead.state]:
            raise _fail(
                f"Lead {lead_id} is {lead.state.value}; only new or demoed leads can be drafted."
            )
        try:
            _refuse_suppressed(store, lead)
            demo_path = demo.resolve() if demo is not None else _stored_demo(store, lead)
            site = store.enrichment(lead_id)
        except (StoreBusyError, SuppressedLeadError) as exc:
            raise _fail(str(exc)) from exc
        try:
            message = draft_intro(lead, sender, demo_path, site=site)
        except (ConfigError, LLMError) as exc:
            raise _fail(f"Could not draft: {exc}") from exc
        try:
            draft = store.add_draft(
                lead_id,
                subject=message.subject,
                body=message.body,
                demo_path=str(demo_path) if demo_path is not None else None,
            )
        except (InvalidTransitionError, StoreBusyError, SuppressedLeadError) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Draft {draft.id} for lead {lead.id} ({lead.name}): {draft.subject}")
    typer.echo("Review it with: outreel-agent review")


def _print_draft(draft: DraftRecord, store: LeadStore) -> None:
    """Prints one draft with its lead, subject and body."""
    lead = store.get(draft.lead_id)
    to = f" <{lead.email}>" if lead.email else " (no email: copy by hand)"
    typer.echo(f"=== Draft {draft.id} · lead {lead.id} · {lead.name}{to}")
    typer.echo(f"Drafted (UTC): {draft.created_at.strftime(_TIME)}")
    if draft.demo_path:
        typer.echo(f"Demo: {draft.demo_path}")
    typer.echo(f"Subject: {draft.subject}")
    typer.echo("")
    typer.echo(draft.body.rstrip("\n"))
    typer.echo("")


@app.command("review")
def review_cmd(ctx: typer.Context) -> None:
    """Print every draft waiting for review, oldest first."""
    with _store(ctx) as store:
        try:
            pending = store.drafts(DraftStatus.PENDING)
            for draft in pending:
                _print_draft(draft, store)
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
    if not pending:
        typer.echo("No drafts waiting for review.")
        return
    typer.echo(
        f"{len(pending)} draft{'' if len(pending) == 1 else 's'} waiting. "
        "Next: outreel-agent approve | edit | reject <id>"
    )


@app.command("approve")
def approve_cmd(ctx: typer.Context, draft_id: DraftId) -> None:
    """Approve a pending draft; its lead moves to approved. Nothing is sent.

    A draft whose lead is on the suppression list is refused; reject it instead.
    """
    with _store(ctx) as store:
        try:
            draft = store.approve_draft(draft_id)
        except (
            DraftNotFoundError,
            DraftNotPendingError,
            InvalidTransitionError,
            StoreBusyError,
            SuppressedLeadError,
        ) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Draft {draft.id} approved; lead {draft.lead_id} is now approved.")


@app.command("reject")
def reject_cmd(
    ctx: typer.Context,
    draft_id: DraftId,
    reason: Annotated[
        str | None,
        typer.Option("--reason", help="Why, kept in the lead's history.", show_default=False),
    ] = None,
) -> None:
    """Reject a pending draft; its lead moves to rejected and is never contacted."""
    reason = reason.strip() if reason and reason.strip() else None
    with _store(ctx) as store:
        try:
            draft = store.reject_draft(draft_id, reason)
        except (
            DraftNotFoundError,
            DraftNotPendingError,
            InvalidTransitionError,
            StoreBusyError,
        ) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Draft {draft.id} rejected; lead {draft.lead_id} will not be contacted.")


@app.command("edit")
def edit_cmd(ctx: typer.Context, draft_id: DraftId) -> None:
    """Open a pending draft in $VISUAL or $EDITOR and save the changes.

    Keep the Subject: line, the "Sent by" line and %UNSUBSCRIBE_URL%; an edit without
    them is not saved.
    """
    with _store(ctx) as store:
        try:
            draft = store.get_draft(draft_id)
            if draft.status is not DraftStatus.PENDING:
                raise DraftNotPendingError(
                    f"Draft {draft_id} is {draft.status.value}, not pending."
                )
        except (DraftNotFoundError, DraftNotPendingError, StoreBusyError) as exc:
            raise _fail(str(exc)) from exc
        current = Message(subject=draft.subject, body=draft.body)
        try:
            text = click.edit(to_editable(current), extension=".txt")
        except click.ClickException as exc:
            raise _fail(f"Could not open an editor: {exc.format_message()}") from exc
        if text is None:
            typer.echo(f"No changes; draft {draft_id} kept as it was.")
            return
        try:
            edited = from_editable(text)
        except ValueError as exc:
            raise _fail(f"Edit not saved: {exc}.") from exc
        if edited == current:
            typer.echo(f"No changes; draft {draft_id} kept as it was.")
            return
        try:
            store.edit_draft(draft_id, subject=edited.subject, body=edited.body)
        except (DraftNotFoundError, DraftNotPendingError, StoreBusyError) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Draft {draft_id} saved.")


def _mail_sender() -> MailSender:
    """The sender of exported messages, from the settings.

    Raises:
        typer.Exit: ``OUTREEL_SENDER_NAME``, ``OUTREEL_SENDER_ADDRESS`` or
            ``OUTREEL_SENDER_EMAIL`` is missing or invalid (status 1).
    """
    sender = _sender()
    email = load_agent_settings().sender_email
    if not email:
        raise _fail(
            "Set OUTREEL_SENDER_EMAIL (the address you send from, which also receives "
            "opt-outs) in the environment or .env."
        )
    try:
        return MailSender(name=sender.name, address=sender.address, email=email)
    except ValidationError as exc:
        raise _fail(f"Invalid OUTREEL_SENDER_EMAIL: {exc.errors()[0]['msg']}.") from exc


def _warn_stale(store: LeadStore, folder: Path) -> None:
    """Names the message files in ``folder`` whose lead must not get them (any more)."""
    for lead in store.leads():
        path = folder / file_name(lead)
        if not path.is_file():
            continue
        if store.is_suppressed(lead):
            typer.echo(f"Delete {path}: lead {lead.id} is on the suppression list.")
        elif lead.state is not LeadState.APPROVED:
            typer.echo(f"Delete {path}: lead {lead.id} is {lead.state.value}.")


def _warn_readdressed(leads: Iterable[LeadRecord], folder: Path) -> None:
    """Names the message files in ``folder`` written for an earlier address of their lead."""
    for lead in leads:
        path = folder / file_name(lead)
        if path.is_file() and addressed_elsewhere(path, lead):
            typer.echo(
                f"Do not send {path}: lead {lead.id} has another email address now. "
                "Write it again with --force."
            )


@app.command("export")
def export_cmd(
    ctx: typer.Context,
    folder: Annotated[
        Path,
        typer.Argument(
            help="Folder for the .eml files; created if needed.",
            file_okay=False,
            show_default=False,
        ),
    ],
    force: Annotated[
        bool, typer.Option("--force", help="Write files that exist already again.")
    ] = False,
) -> None:
    """Write every approved draft as an .eml file to open and send from your mail client.

    Needs OUTREEL_SENDER_NAME, OUTREEL_SENDER_ADDRESS and OUTREEL_SENDER_EMAIL. The
    suppression list is checked again. Leads stay approved. Nothing is sent. At most as many
    messages as OUTREEL_DAILY_SEND_CAP still allows today are written, oldest first.
    """
    sender = _mail_sender()
    cap = load_agent_settings().daily_send_cap
    written = kept = skipped = 0
    with _store(ctx) as store:
        try:
            folder.mkdir(parents=True, exist_ok=True)
            _warn_stale(store, folder)
            items = store.approved_drafts()
            left = cap - store.sent_today()
            # With --force, a file is named only if it is not written again below.
            waiting = {item.lead.id: item.lead for item in items if not item.suppressed}
            if not force or left <= 0:
                _warn_readdressed(waiting.values(), folder)
                waiting.clear()
            if items and left <= 0:
                raise _fail(
                    f"Nothing exported: the daily cap of {cap} is reached. "
                    "Go on after midnight UTC, or raise OUTREEL_DAILY_SEND_CAP."
                )
            for index, item in enumerate(items):
                if written + kept >= left:
                    typer.echo(
                        f"Held back {_count(len(items) - index, 'approved draft')}: "
                        f"the daily cap of {cap} allows {left} more today."
                    )
                    break
                lead = item.lead
                path = folder / file_name(lead)
                try:
                    message = build_message(item, sender)
                except ExportError as exc:
                    skipped += 1
                    typer.echo(f"Lead {lead.id} ({lead.name}) not exported: {exc}.")
                    continue
                if path.exists() and not force:
                    kept += 1
                    logger.info("%s exists; kept (use --force to write it again)", path)
                    continue
                write_message(message, path)
                written += 1
                typer.echo(f"Message: {path}")
            _warn_readdressed(waiting.values(), folder)
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
        except OSError as exc:
            raise _fail(f"Cannot write to {folder}: {exc.strerror or exc}.") from exc
    typer.echo(f"Exported {written}, already there {kept}, not exported {skipped}. Nothing sent.")


LeadId = Annotated[int, typer.Argument(help="Lead id from `leads list`.", show_default=False)]
Note = Annotated[
    str | None,
    typer.Option("--note", help="Kept in the lead's history.", show_default=False),
]


def _record(ctx: typer.Context, lead_id: int, to_state: LeadState, note: str | None) -> None:
    """Moves a lead to ``to_state`` as the operator reports, and says so.

    Raises:
        typer.Exit: The lead is unknown, suppressed or in another state, or the daily cap is
            reached (status 1).
    """
    note = note.strip() if note and note.strip() else None
    with _store(ctx) as store:
        try:
            if to_state is LeadState.SENT:
                cap = load_agent_settings().daily_send_cap
                lead = store.mark_sent(lead_id, cap=cap, note=note)
            else:
                lead = store.transition(lead_id, to_state, note)
        except (
            InvalidTransitionError,
            LeadNotFoundError,
            SendCapError,
            StoreBusyError,
            SuppressedLeadError,
        ) as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Lead {lead.id} ({lead.name}) is now {lead.state.value}.")


@app.command("mark-sent")
def mark_sent_cmd(ctx: typer.Context, lead_id: LeadId, note: Note = None) -> None:
    """Record that you sent a lead's approved message; approved -> sent.

    Refused once OUTREEL_DAILY_SEND_CAP leads (default 20) were marked today (UTC).
    """
    _record(ctx, lead_id, LeadState.SENT, note)


@app.command("mark-replied")
def mark_replied_cmd(ctx: typer.Context, lead_id: LeadId, note: Note = None) -> None:
    """Record that a lead answered; sent -> replied."""
    _record(ctx, lead_id, LeadState.REPLIED, note)


@app.command("won")
def won_cmd(ctx: typer.Context, lead_id: LeadId, note: Note = None) -> None:
    """Record that a lead became a client; replied -> won."""
    _record(ctx, lead_id, LeadState.WON, note)


@app.command("lost")
def lost_cmd(ctx: typer.Context, lead_id: LeadId, note: Note = None) -> None:
    """Record that a lead did not answer or said no; sent or replied -> lost."""
    _record(ctx, lead_id, LeadState.LOST, note)


def _read_reply(source: str) -> str:
    """Reads a pasted reply from a file, or from standard input for ``-``.

    Returns:
        What the lead wrote, without quoted lines.

    Raises:
        typer.Exit: It cannot be read, is not UTF-8 text, is too long or is empty (status 1).
    """
    try:
        if source == "-":
            data = sys.stdin.buffer.read(MAX_REPLY_BYTES + 1)
        else:
            with Path(source).open("rb") as file:
                data = file.read(MAX_REPLY_BYTES + 1)
        text = data.decode("utf-8-sig")
    except OSError as exc:
        raise _fail(f"Cannot read {source}: {exc.strerror or exc}.") from exc
    except UnicodeDecodeError as exc:
        raise _fail(f"{source} is not UTF-8 text.") from exc
    if len(data) > MAX_REPLY_BYTES:
        raise _fail(f"{source} is too long for a reply; paste only its text.")
    reply = clean_reply(text)
    if not reply:
        raise _fail(f"{source} holds no text besides quoted lines (starting with >).")
    return reply


@app.command("triage")
def triage_cmd(
    ctx: typer.Context,
    lead_id: LeadId,
    source: Annotated[
        str,
        typer.Argument(
            metavar="FILE", help="Text file with the reply, or - for stdin.", show_default=False
        ),
    ],
) -> None:
    """Sort a lead's reply and suggest an answer for you to check and send.

    An explicit opt-out ("unsubscribe", "stop emailing us") puts the lead on the suppression
    list at once, without an LLM. Any other reply to a sent message goes to the LLM set for
    reply_triage, and the lead moves from sent to replied. The reply is not stored and nothing
    is sent.
    """
    reply = _read_reply(source)
    opt_out = find_opt_out(reply)
    with _store(ctx) as store:
        try:
            lead = store.get(lead_id)
            if opt_out is not None:
                result = store.unsubscribe(lead.email or lead.domain, f"reply says {opt_out!r}")
                typer.echo(f"Lead {lead_id} ({lead.name}): {ReplyCategory.UNSUBSCRIBE.label}")
                typer.echo(
                    f"The reply says {opt_out!r}: {result.suppression.value} is on the "
                    f"suppression list; {_count(len(result.moved), 'lead')} moved to "
                    "unsubscribed. Do not answer."
                )
                return
            if lead.state not in {LeadState.SENT, LeadState.REPLIED}:
                raise _fail(
                    f"Lead {lead_id} is {lead.state.value}; only replies of sent or replied "
                    "leads can be sorted."
                )
            _refuse_suppressed(store, lead)
            try:
                triage = triage_reply(lead, reply)
            except (ConfigError, LLMError) as exc:
                raise _fail(f"Could not sort the reply: {exc}") from exc
            typer.echo(f"Lead {lead_id} ({lead.name}): {triage.category.label}")
            typer.echo(f"Summary: {triage.summary}")
            if triage.category is ReplyCategory.UNSUBSCRIBE:
                typer.echo(
                    "This reads like an opt-out. If it is, do not answer and run: "
                    f"outreel-agent unsubscribe {lead.email or lead.domain}"
                )
            else:
                if triage.category in BUYING_SIGNALS:
                    typer.echo("Buying signal: answer soon.")
                typer.echo("Suggested answer (check it before you send it):\n")
                typer.echo(f"{triage.answer}\n")
            if lead.state is LeadState.SENT:
                note = f"reply sorted: {triage.category.label}"
                store.transition(lead_id, LeadState.REPLIED, note)
                typer.echo(f"Lead {lead_id} is now replied.")
        except (
            InvalidTransitionError,
            LeadNotFoundError,
            StoreBusyError,
            SuppressedLeadError,
        ) as exc:
            raise _fail(str(exc)) from exc


@app.command("unsubscribe")
def unsubscribe_cmd(
    ctx: typer.Context,
    value: Annotated[
        str,
        typer.Argument(
            help="Email address, or domain / website, never to contact again.",
            show_default=False,
        ),
    ],
    reason: Annotated[
        str | None,
        typer.Option(
            "--reason", help="Why, kept with the entry and in history.", show_default=False
        ),
    ] = None,
) -> None:
    """Put an email address or domain on the suppression list.

    Matching leads in approved, sent or replied move to unsubscribed; leads in other states
    keep their state but can no longer be drafted or approved. Nothing is sent.
    """
    reason = reason.strip() if reason and reason.strip() else None
    with _store(ctx) as store:
        try:
            result = store.unsubscribe(value, reason)
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
        except ValueError as exc:
            raise _fail(f"Not suppressed: {exc}.") from exc
    entry = result.suppression
    for lead in result.untouched:
        logger.info(
            "Lead %d is %s; state left as it is (suppressed: it will not be drafted or approved)",
            lead.id,
            lead.state.value,
        )
    status = "Suppressed" if result.created else "Already suppressed"
    moved = len(result.moved)
    typer.echo(
        f"{status} {entry.kind.value} {entry.value}; "
        f"{moved} lead{'' if moved == 1 else 's'} moved to unsubscribed, "
        f"{len(result.untouched)} other matching left as they are."
    )


def _rate(part: int, whole: int, noun: str) -> str:
    """The share ``part`` is of ``whole``, e.g. ``"15.0% (3 of 20 sent)"``."""
    return (f"{part / whole:.1%}" if whole else "-") + f" ({part} of {whole} {noun})"


@app.command("stats")
def stats_cmd(
    ctx: typer.Context,
    since: Annotated[
        datetime | None,
        typer.Option(
            formats=["%Y-%m-%d"],
            metavar="YYYY-MM-DD",
            help="Only leads that entered a state on or after this UTC day.",
        ),
    ] = None,
) -> None:
    """Show how many leads entered each state, the reply rate and the LLM cost per lead.

    Moved on counts leads that reached the next stage, dropped those that were skipped,
    rejected, lost or unsubscribed from that state.
    """
    day = since.date() if since is not None else None
    with _store(ctx) as store:
        try:
            stats = funnel(store.histories().values(), day)
            leads = store.leads()
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
    if day is not None:
        typer.echo(f"Since {day.isoformat()} (UTC)")
    table = Table("State", "Entered", "Waiting", "Moved on", "Dropped", "Conversion")
    for row in stats.values():
        final = not TRANSITIONS[row.state]
        table.add_row(
            row.state.value,
            str(row.entered),
            "-" if final else str(row.waiting),
            "-" if final else str(row.moved_on),
            "-" if final else str(row.dropped),
            "-" if row.conversion is None else f"{row.conversion:.1%}",
        )
    Console().print(table)
    sent, replied = stats[LeadState.SENT], stats[LeadState.REPLIED]
    typer.echo(f"Reply rate: {_rate(sent.moved_on, sent.entered, 'sent')}")
    typer.echo(f"Win rate: {_rate(replied.moved_on, replied.entered, 'replied')}")
    records = load_records()
    if records is not None:
        typer.echo(summary_line(cost_by_lead(records, leads), day))


@app.command("todo")
def todo_cmd(
    ctx: typer.Context,
    follow_up_days: Annotated[
        int,
        typer.Option(
            "--follow-up-days",
            min=1,
            metavar="N",
            help="List sent leads without a reply after this many days.",
        ),
    ] = 7,
) -> None:
    """Show what to do next for each lead, with the commands to run.

    Replies to answer, approved messages to send, drafts and demos to review, and sent leads
    without a reply. It changes nothing and contacts nobody.
    """
    now = datetime.now(UTC).replace(tzinfo=None)
    with _store(ctx) as store:
        try:
            steps = todo(store, follow_up_days=follow_up_days, now=now)
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
    chosen: Path | None = ctx.find_root().params.get("db")
    program = "outreel-agent" + (f" --db {shlex.quote(str(chosen))}" if chosen else "")
    for kind, group in groupby(steps, key=lambda step: step.kind):
        items = list(group)
        typer.echo(f"{kind.value} ({len(items)})")
        for step in items:
            typer.echo(f"  Lead {step.lead.id} ({step.lead.name}): {step.why}")
            for command in step.commands:
                typer.echo(f"    {program} {command}")
        typer.echo("")
    typer.echo(f"{_count(len(steps), 'lead')} waiting for you." if steps else "Nothing to do.")


@app.command("backup")
def backup_cmd(
    ctx: typer.Context,
    file: Annotated[
        Path, typer.Argument(help="File to write.", dir_okay=False, show_default=False)
    ],
    force: Annotated[bool, typer.Option("--force", help="Replace an existing file.")] = False,
) -> None:
    """Copy the lead store to a file, safely also while other commands use it.

    The copy is checked before it takes its place. The live store is never overwritten.
    """
    try:
        leads = back_up(ctx.find_root().obj, file, force=force)
    except (BackupError, StoreBusyError) as exc:
        raise _fail(str(exc)) from exc
    typer.echo(f"Backed up {_count(leads, 'lead')} to {file}")


@suppressions_app.command("list")
def suppressions_list_cmd(ctx: typer.Context) -> None:
    """Print the suppression list as a table, oldest first."""
    with _store(ctx) as store:
        try:
            entries = store.list_suppressions()
        except StoreBusyError as exc:
            raise _fail(str(exc)) from exc
    table = Table("ID", "Kind", "Value", "Reason", "Added (UTC)")
    for entry in entries:
        table.add_row(
            str(entry.id),
            entry.kind.value,
            Text(entry.value),
            Text(entry.reason or ""),
            entry.created_at.strftime(_TIME),
        )
    Console().print(table)
    typer.echo(f"{len(entries)} entr{'y' if len(entries) == 1 else 'ies'}.")
