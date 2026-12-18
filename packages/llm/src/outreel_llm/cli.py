"""``outreel-llm check`` shows which models can run; ``outreel-llm usage`` sums the cost ledger.

Neither command makes network calls.
"""

from __future__ import annotations

from collections import defaultdict
from enum import StrEnum
from typing import Annotated

import typer

from . import ledger
from .config import ConfigError
from .gateway import LLM
from .log import configure_logging
from .settings import Settings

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
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from e


@app.callback()
def _main() -> None:
    """Inspect LLM providers, routes and spending (config/llm.toml)."""
    configure_logging(Settings().log_level)


@app.command()
def check() -> None:
    """Show providers, whether their keys are set, and each task's route."""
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


@app.command()
def usage(
    by: Annotated[GroupBy, typer.Option(help="Ledger field to group by.")] = GroupBy.TASK,
) -> None:
    """Sum calls, tokens and cost from the ledger."""
    llm = _load()
    records = ledger.read(llm.ledger_path) if llm.ledger_path is not None else []
    if not records:
        typer.echo("No usage recorded yet.")
        return
    totals: dict[str, list[float]] = defaultdict(lambda: [0, 0, 0, 0.0])
    for r in records:
        t = totals[getattr(r, by.value)]
        t[0] += 1
        t[1] += r.input_tokens
        t[2] += r.output_tokens
        t[3] += r.cost_usd
    typer.echo(f"{by.value:20} {'calls':>6} {'in tok':>10} {'out tok':>10} {'USD':>10}")
    for key, (n, i, o, c) in sorted(totals.items(), key=lambda kv: -kv[1][3]):
        typer.echo(f"{key:20} {n:>6.0f} {i:>10.0f} {o:>10.0f} {c:>10.4f}")
    typer.echo(
        f"{'total':20} {sum(t[0] for t in totals.values()):>6.0f} {'':>10} {'':>10} "
        f"{sum(t[3] for t in totals.values()):>10.4f}"
    )
