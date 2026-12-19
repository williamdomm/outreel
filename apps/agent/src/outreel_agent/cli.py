"""Command line: ``outreel-agent leads import | list | show``.

Results go to stdout; progress and diagnostics are log records on stderr.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from outreel_llm import configure_logging
from outreel_llm.settings import Settings

from .importer import CsvFormatError, import_csv
from .leads import LeadState
from .settings import AgentSettings
from .store import LeadNotFoundError, LeadStore

logger = logging.getLogger(__name__)

app = typer.Typer(
    name="outreel-agent",
    help="Outreach pipeline: lead store and tracking.",
    no_args_is_help=True,
    add_completion=False,
)
leads_app = typer.Typer(
    help="Import, list and inspect leads.", no_args_is_help=True, add_completion=False
)
app.add_typer(leads_app, name="leads")

_TIME = "%Y-%m-%d %H:%M"


@app.callback()
def _main(
    ctx: typer.Context,
    log_level: Annotated[
        str | None,
        typer.Option(
            "--log-level",
            "-v",
            help="Logging level, e.g. DEBUG or WARNING (default: $OUTREEL_LOG_LEVEL or INFO).",
            show_default=False,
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
) -> None:
    """Outreach pipeline: lead store and tracking."""
    configure_logging(log_level or Settings().log_level)
    ctx.obj = db if db is not None else AgentSettings().agent_db


def _fail(message: str) -> typer.Exit:
    """Prints ``message`` to stderr and returns the exit to raise (status 1)."""
    typer.echo(message, err=True)
    return typer.Exit(code=1)


def _store(ctx: typer.Context) -> LeadStore:
    """Opens the lead store chosen by ``--db`` or the settings."""
    path: Path = ctx.find_root().obj
    return LeadStore(path)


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
) -> None:
    """Import leads from a CSV file, skipping invalid rows and known domains."""
    with _store(ctx) as store:
        try:
            report = import_csv(csv_file, store)
        except CsvFormatError as exc:
            raise _fail(str(exc)) from exc
    for problem in report.invalid:
        logger.warning("Line %d invalid: %s", problem.line, problem.reason)
    for problem in report.duplicates:
        logger.info("Line %d duplicate: %s", problem.line, problem.reason)
    typer.echo(
        f"Imported {len(report.imported)}, duplicates {len(report.duplicates)}, "
        f"invalid {len(report.invalid)}."
    )


@leads_app.command("list")
def list_cmd(
    ctx: typer.Context,
    state: Annotated[
        LeadState | None,
        typer.Option("--state", help="Only leads in this state.", show_default=False),
    ] = None,
) -> None:
    """Print leads as a table, oldest first."""
    with _store(ctx) as store:
        leads = store.leads(state)
    table = Table("ID", "Name", "Domain", "Email", "Niche", "State", "Added (UTC)")
    for lead in leads:
        table.add_row(
            str(lead.id),
            lead.name,
            lead.domain,
            lead.email or "",
            lead.niche or "",
            lead.state.value,
            lead.created_at.strftime(_TIME),
        )
    Console().print(table)
    typer.echo(f"{len(leads)} lead{'' if len(leads) == 1 else 's'}.")


@leads_app.command("show")
def show_cmd(
    ctx: typer.Context,
    lead_id: Annotated[int, typer.Argument(help="Lead id from `leads list`.", show_default=False)],
) -> None:
    """Print one lead and its full state history."""
    with _store(ctx) as store:
        try:
            lead = store.get(lead_id)
            history = store.history(lead_id)
        except LeadNotFoundError as exc:
            raise _fail(str(exc)) from exc
    typer.echo(f"Lead {lead.id}: {lead.name}")
    typer.echo(f"Website: {lead.website}")
    typer.echo(f"Domain: {lead.domain}")
    typer.echo(f"Email: {lead.email or '-'}")
    typer.echo(f"Niche: {lead.niche or '-'}")
    typer.echo(f"State: {lead.state.value}")
    table = Table("When (UTC)", "From", "To", "Note")
    for entry in history:
        table.add_row(
            entry.at.strftime(_TIME),
            entry.from_state.value if entry.from_state else "-",
            entry.to_state.value,
            entry.note or "",
        )
    Console().print(table)
