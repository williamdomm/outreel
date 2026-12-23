"""``outreel-agent eval``: run the evaluation cases and print pass rates and cost."""

from __future__ import annotations

import logging
from enum import StrEnum
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table
from rich.text import Text

from outreel_llm import LLM, ConfigError, LLMError, echo_error

from .cases import load_cases
from .runner import CaseResult, models_with_key, run_cases, summarise

logger = logging.getLogger(__name__)


class EvalTask(StrEnum):
    """The tasks that have evaluation cases."""

    VIDEO_SCRIPT = "video_script"
    LEAD_SCORE = "lead_score"
    OUTREACH_MESSAGE = "outreach_message"
    REPLY_TRIAGE = "reply_triage"


def _fail(message: str) -> typer.Exit:
    """Prints ``message`` to stderr and returns the exit to raise (status 1)."""
    echo_error(message, logger)
    return typer.Exit(code=1)


def eval_cmd(
    task: Annotated[
        list[EvalTask] | None,
        typer.Option("--task", help="Only this task (repeatable; default: all four)."),
    ] = None,
    model: Annotated[
        list[str] | None,
        typer.Option(
            "--model",
            metavar="ALIAS",
            help="Use this model from config/llm.toml, not the routes (repeatable, to compare).",
        ),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", help="Really call the models. This costs money.")
    ] = False,
) -> None:
    """Check the prompts on invented cases with real, billed model calls (needs --yes)."""
    eval_set = load_cases()
    tasks = list(dict.fromkeys(task or EvalTask))
    cases = {name: group for name, group in eval_set.by_task().items() if name in tasks}
    models: list[str | None] = [*dict.fromkeys(model)] if model else [None]
    try:
        llm = LLM.load()
        for alias in models:
            llm.for_evaluation(lambda record, output: None, model=alias)  # is it in the config?
    except ConfigError as e:
        raise _fail(str(e)) from e

    typer.echo(f"Evaluation set version {eval_set.version}")
    without_key: list[str] = []
    for alias in models:
        for name, group in cases.items():
            ready = models_with_key(llm, name, alias)
            typer.echo(f"  {name:18} {len(group)} calls to {' -> '.join(ready) or 'no model'}")
            if not ready:
                without_key.append(name if alias is None else f"{alias} ({name})")
    if not yes:
        raise _fail("Nothing was sent. These are real, billed calls: add --yes to make them.")
    if without_key:
        raise _fail(
            f"Nothing was sent. No API key for {', '.join(without_key)}; see: outreel-llm check"
        )

    results: list[CaseResult] = []
    stopped: LLMError | None = None
    try:
        for result in run_cases(llm, cases, models):
            results.append(result)
            state = "passed" if result.passed else "failed"
            logger.info("%s/%s: %s (%s)", result.task, result.case, state, result.model)
    except LLMError as e:  # a spending cap or a damaged ledger: no later call would be sent
        stopped = e
    if results:
        _print_results(results)
    if stopped is not None:
        total = len(models) * sum(map(len, cases.values()))
        raise _fail(f"Stopped after {len(results)} of {total} cases: {stopped}") from stopped


def _print_results(results: list[CaseResult]) -> None:
    """Prints a table per task and model, then every failed case and the totals."""
    table = Table("Task", "Model", "Cases", "Passed", "Pass rate", "Cost (USD)", "Avg time")
    for row in summarise(results):
        table.add_row(
            row.task,
            Text(row.model),
            str(row.cases),
            str(row.passed),
            f"{row.passed / row.cases:.0%}",
            f"{row.cost_usd:.4f}",
            f"{row.seconds / row.cases:.1f} s",
        )
    Console().print(table)
    for result in results:
        for problem in result.problems:
            typer.echo(f"{result.task}/{result.case} ({result.model}): {problem}")
    passed = sum(result.passed for result in results)
    cost = sum(result.cost_usd for result in results)
    typer.echo(f"{passed} of {len(results)} cases passed, ${cost:.4f} spent.")
    failed = sum(result.failed for result in results)
    if failed:
        typer.echo(f"{failed} without an answer: a provider may have billed them all the same.")
