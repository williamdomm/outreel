"""``outreel-llm check`` shows which models can run; ``outreel-llm usage`` sums the cost ledger.

Neither makes network calls. ``outreel-llm ping`` is the exception: it sends one real, billed
request to check that a route's keys work.
"""

from __future__ import annotations

import importlib.metadata
import logging
from datetime import date, datetime
from enum import StrEnum
from typing import Annotated

import typer
from pydantic import BaseModel

from . import ledger
from .config import DEFAULT_ROUTE, ConfigError
from .errors import LLMError
from .gateway import LLM
from .ledger import LedgerError
from .log import LogLevel, configure_logging, echo_error
from .settings import SettingsError, load_settings

logger = logging.getLogger(__name__)

app = typer.Typer(
    name="outreel-llm",
    help="Inspect LLM providers, routes and spending (config/llm.toml).",
    no_args_is_help=True,
    add_completion=False,
)


class GroupBy(StrEnum):
    """Ledger field that ``usage`` groups by."""

    TASK = "task"
    MODEL = "model"
    PROVIDER = "provider"


def _load() -> LLM:
    """Loads the gateway, turning a config problem into one message on stderr.

    Returns:
        The gateway.

    Raises:
        typer.Exit: ``config/llm.toml`` is missing or invalid (status 1).
    """
    try:
        return LLM.load()
    except ConfigError as e:
        echo_error(str(e), logger)
        raise typer.Exit(code=1) from e


def _show_version(value: bool) -> None:
    """Prints ``outreel-llm X.Y.Z`` and exits when ``--version`` is given.

    Runs eagerly, before settings are loaded, so it works without a valid setup.

    Args:
        value: Whether ``--version`` was passed.

    Raises:
        typer.Exit: Always (status 0) when ``value`` is true.
    """
    if value:
        typer.echo(f"outreel-llm {importlib.metadata.version('outreel-llm')}")
        raise typer.Exit(0)


@app.callback()
def _main(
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
    """Inspect LLM providers, routes and spending (config/llm.toml)."""
    try:
        settings = load_settings()
    except SettingsError as e:
        echo_error(str(e), logger)
        raise typer.Exit(code=1) from e
    configure_logging(log_level or settings.log_level, settings.log_format)


@app.command()
def check() -> None:
    """Show providers, whether their keys are set, each task's route and the time limits."""
    llm = _load()
    typer.echo("Providers:")
    for name, p in llm.config.providers.items():
        state = "ready" if llm.has_key(name) else f"no key (set {p.api_key_env})"
        typer.echo(f"  {name:12} {p.kind:9} {state}")
    typer.echo("\nRoutes (first model with a key is used, the rest are fallbacks):")
    for task, aliases in llm.config.routes.items():
        marks = [
            a + ("" if llm.has_key(llm.config.models[a].provider) else " (no key)") for a in aliases
        ]
        typer.echo(f"  {task:18} " + " -> ".join(marks))
    timeouts = llm.config.timeouts
    own = "".join(f", {task} {seconds:g} s" for task, seconds in timeouts.tasks.items())
    typer.echo(f"\nTime limit per request: {timeouts.request_seconds:g} s{own}")


@app.command()
def ping(
    task: Annotated[
        str, typer.Argument(help="Task whose route is tried; unknown tasks use the default.")
    ] = DEFAULT_ROUTE,
) -> None:
    """Send one tiny request to check keys. This is a real, billed call (it is in the ledger)."""
    llm = _load()
    if task not in llm.config.routes:
        echo_error(
            f"No route for {task!r}; using the {DEFAULT_ROUTE!r} route.", logger, logging.WARNING
        )
    try:
        reply, record = llm.ping(task)
    except LLMError as e:
        echo_error(str(e), logger)
        raise typer.Exit(code=1) from e
    typer.echo(f"Answered by  {record.model} ({record.provider}: {record.model_id})")
    typer.echo(f"Latency      {record.seconds:.2f} s")
    typer.echo(f"Tokens       {record.input_tokens} in, {record.output_tokens} out")
    typer.echo(f"Cost         ${record.cost_usd:.6f}")
    typer.echo(f"Reply        {' '.join(reply.split())[:80]}")


class CapReport(BaseModel):
    """One ``[limits]`` cap and today's spending against it.

    Attributes:
        name: ``"daily"`` or ``"task NAME"``.
        cap_usd: The cap in USD.
        spent_usd: Spent today (UTC) in USD.
        left_usd: What is left before the cap, never below zero.
        reached: Whether the cap is reached, so further calls are refused.
    """

    name: str
    cap_usd: float
    spent_usd: float
    left_usd: float
    reached: bool


class UsageReport(BaseModel):
    """What ``outreel-llm usage --json`` prints.

    Attributes:
        by: The field the groups are keyed by.
        since: First UTC day counted with ``--since``, else ``None``.
        day: The UTC day counted with ``--today``, else ``None``.
        groups: Totals per value of `by`, most expensive first.
        total: Totals over all counted calls.
        caps: Today's spending against each cap with ``--today`` (empty when no cap is set),
            else ``None``.
    """

    by: GroupBy
    since: date | None = None
    day: date | None = None
    groups: list[ledger.GroupTotals]
    total: ledger.Totals
    caps: list[CapReport] | None = None


@app.command()
def usage(
    by: Annotated[GroupBy, typer.Option(help="Ledger field to group by.")] = GroupBy.TASK,
    today: Annotated[
        bool,
        typer.Option("--today", help="Only today's calls (UTC), with the [limits] caps."),
    ] = False,
    since: Annotated[
        datetime | None,
        typer.Option(
            formats=["%Y-%m-%d"],
            metavar="YYYY-MM-DD",
            help="Only calls on or after this UTC day.",
        ),
    ] = None,
    as_json: Annotated[
        bool, typer.Option("--json", help="Print the totals as JSON instead of a table.")
    ] = False,
) -> None:
    """Sum calls, tokens and cost from the ledger."""
    if today and since is not None:
        raise typer.BadParameter("cannot be combined with --today", param_hint="'--since'")
    llm = _load()
    try:
        records = ledger.read(llm.ledger_path) if llm.ledger_path is not None else []
    except LedgerError as e:
        echo_error(str(e), logger)
        raise typer.Exit(code=1) from e
    first = since.date() if since is not None else None
    day = ledger.today() if today else None
    if first is not None:
        records = ledger.since(records, first)
    if day is not None:
        records = ledger.on_day(records, day)
    groups = ledger.group(records, by.value)
    total = ledger.Totals()
    for r in records:
        total.add(r)
    caps = _caps(llm, records) if today else None
    if as_json:
        report = UsageReport(by=by, since=first, day=day, groups=groups, total=total, caps=caps)
        typer.echo(report.model_dump_json(indent=2))
        return
    if day is not None:
        typer.echo(f"Today ({day.isoformat()} UTC)")
    if first is not None:
        typer.echo(f"Since {first.isoformat()} (UTC)")
    if not records:
        if day is not None:
            typer.echo("No usage recorded today.")
        elif first is not None:
            typer.echo(f"No usage recorded since {first.isoformat()}.")
        else:
            typer.echo("No usage recorded yet.")
    else:
        _print_totals(groups, total, by)
    if caps is not None:
        _print_caps(caps)


def _print_totals(groups: list[ledger.GroupTotals], total: ledger.Totals, by: GroupBy) -> None:
    """Prints calls, tokens and cost per group, then the total."""
    typer.echo(f"{by.value:20} {'calls':>6} {'in tok':>10} {'out tok':>10} {'USD':>10}")
    for g in groups:
        typer.echo(
            f"{g.key:20} {g.calls:>6} {g.input_tokens:>10} {g.output_tokens:>10} "
            f"{g.cost_usd:>10.4f}"
        )
    typer.echo(f"{'total':20} {total.calls:>6} {'':>10} {'':>10} {total.cost_usd:>10.4f}")


def _caps(llm: LLM, records: list[ledger.UsageRecord]) -> list[CapReport]:
    """Returns today's spending against each ``[limits]`` cap; empty when none is set."""
    limits = llm.config.limits
    pairs: list[tuple[str, float, float]] = []
    if limits.daily_usd is not None:
        pairs.append(("daily", limits.daily_usd, ledger.spent(records)))
    for task, cap in limits.tasks.items():
        pairs.append((f"task {task}", cap, ledger.spent(records, task=task)))
    return [
        CapReport(
            name=name,
            cap_usd=cap,
            spent_usd=spent,
            left_usd=max(cap - spent, 0.0),
            reached=spent >= cap,
        )
        for name, cap, spent in pairs
    ]


def _print_caps(caps: list[CapReport]) -> None:
    """Prints today's spending against each cap, or that none is set."""
    if not caps:
        typer.echo("\nNo spending cap set ([limits] in config/llm.toml).")
        return
    typer.echo("\nCaps (UTC day):")
    for c in caps:
        state = "reached" if c.reached else f"${c.left_usd:.4f} left"
        typer.echo(f"  {c.name:20} ${c.spent_usd:.4f} of ${c.cap_usd:.2f} ({state})")
