"""Runs evaluation cases against real models and counts passes, cost and time."""

from __future__ import annotations

import logging
from collections.abc import Iterable, Iterator, Mapping, Sequence

from pydantic import BaseModel, ConfigDict

from outreel_llm import LLM, BudgetExceeded, LedgerError, LLMError, NoProviderAvailable, UsageRecord

from .cases import Case

logger = logging.getLogger(__name__)

NO_ANSWER = "(no answer)"
"""Shown as the model of a case that no model on the route answered."""

MAX_REASON = 300
"""Most characters of an error kept as a problem."""


class CaseResult(BaseModel):
    """How one case went.

    Attributes:
        task: The case's task.
        case: The case's id.
        model: Alias of the model that answered, or `NO_ANSWER`.
        problems: What was wrong; empty when the case passed.
        cost_usd: Cost of the call, as written to the ledger; 0 when it failed.
        seconds: Duration of the call; 0 when it failed.
        failed: Whether the call failed, so its cost is unknown.
    """

    model_config = ConfigDict(frozen=True)

    task: str
    case: str
    model: str
    problems: list[str]
    cost_usd: float = 0.0
    seconds: float = 0.0
    failed: bool = False

    @property
    def passed(self) -> bool:
        """Whether nothing was wrong."""
        return not self.problems


class Summary(BaseModel):
    """The results of one task with one model.

    Attributes:
        task: The task.
        model: The model's alias.
        cases: Cases run.
        passed: Cases without a problem.
        cost_usd: What they cost together.
        seconds: Time their calls took together.
    """

    task: str
    model: str
    cases: int = 0
    passed: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


def models_with_key(llm: LLM, task: str, model: str | None) -> list[str]:
    """The models that would serve a task, in order: ``model`` or its route, if it has a key."""
    configs = [llm.config.models[model]] if model is not None else llm.config.route(task)
    return [cfg.alias for cfg in configs if llm.has_key(cfg.provider)]


def run_case(llm: LLM, case: Case, model: str | None = None) -> CaseResult:
    """Runs one case: one real call, billed and written to the ledger.

    Args:
        llm: The gateway.
        case: The case.
        model: Alias of the model to use; ``None`` uses the task's route.

    Returns:
        The result; a failed call and an answer the product refuses count as problems.

    Raises:
        BudgetExceeded: A spending cap is reached; nothing was sent.
        LedgerError: The caps cannot be checked; nothing was sent.
        NoProviderAvailable: No model has an API key; nothing was sent.
    """
    calls: list[tuple[UsageRecord, object]] = []
    watched = llm.for_evaluation(lambda record, output: calls.append((record, output)), model=model)
    problems: list[str] = []
    try:
        case.run(watched)
    except (BudgetExceeded, LedgerError, NoProviderAvailable):
        raise
    except (LLMError, ValueError) as e:
        problems.append(" ".join(str(e).split())[:MAX_REASON])
    for _, output in calls:
        logger.debug("%s/%s answered: %r", case.task, case.id, output)
        problems += case.check(output)
    return CaseResult(
        task=case.task,
        case=case.id,
        model=calls[-1][0].model if calls else model or NO_ANSWER,
        problems=problems,
        cost_usd=sum(record.cost_usd for record, _ in calls),
        seconds=sum(record.seconds for record, _ in calls),
        failed=not calls,
    )


def run_cases(
    llm: LLM, cases: Mapping[str, Sequence[Case]], models: Sequence[str | None]
) -> Iterator[CaseResult]:
    """Runs the cases one after another, all of them per model.

    Args:
        llm: The gateway.
        cases: The cases by task.
        models: Aliases to compare; ``None`` stands for the routes.

    Yields:
        Each result as soon as it is known, so none is lost when a later case raises.
    """
    for model in models:
        for group in cases.values():
            for case in group:
                yield run_case(llm, case, model)


def summarise(results: Iterable[CaseResult]) -> list[Summary]:
    """Adds up results per task and model, tasks together, in the order they first came."""
    table: dict[str, dict[str, Summary]] = {}
    for result in results:
        row = table.setdefault(result.task, {}).setdefault(
            result.model, Summary(task=result.task, model=result.model)
        )
        row.cases += 1
        row.passed += result.passed
        row.cost_usd += result.cost_usd
        row.seconds += result.seconds
    return [row for rows in table.values() for row in rows.values()]
