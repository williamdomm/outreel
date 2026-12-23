"""The `LLM` gateway: task routes, fallbacks, structured output, the cost ledger and caps."""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import TypeVar

from pydantic import SecretStr
from pydantic_ai import Agent
from pydantic_ai.exceptions import (
    AgentRunError,
    ContentFilterError,
    FallbackExceptionGroup,
    ModelAPIError,
    OutputTokenLimitExceeded,
    UserError,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models import Model
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.output import OutputSpec
from pydantic_ai.settings import ModelSettings

from . import ledger
from .config import (
    DEFAULT_ROUTE,
    ConfigError,
    LLMConfig,
    ModelConfig,
    ProviderConfig,
    find_config,
)
from .errors import LLMError
from .log import hide_secret
from .models import build_model, output_spec
from .settings import env_files, resolve_api_key

logger = logging.getLogger(__name__)

T = TypeVar("T")

TEST_PROVIDER = "test"
"""Provider name recorded in the ledger for calls served by a model override."""

FALLBACK_ON = (ModelAPIError, ContentFilterError, OutputTokenLimitExceeded)
"""Model failures that move a route on to its next model: API errors, among them a request that
ran out of time (``ModelRequestTimeout``), refusals and cut-off output."""


PING_INSTRUCTIONS = "You are a connectivity check. Reply with the single word: pong"
"""System instructions of `LLM.ping`, kept short so the call costs almost nothing."""

PING_PROMPT = "ping"
"""User prompt of `LLM.ping`."""

_REFERENCE = re.compile(r"[a-z][a-z_]*:[A-Za-z0-9_-]{1,64}")
"""A call's reference: a kind and an id, with no room for an email address or a sentence."""


class NoProviderAvailable(LLMError):  # noqa: N818 -- public name kept for API stability.
    """No model routed to the task has an API key set."""


class BudgetExceeded(LLMError):  # noqa: N818 -- reads as a state, like NoProviderAvailable.
    """A daily spending cap from ``[limits]`` is reached; no model was called.

    Attributes:
        task: The task that was refused.
        scope: ``"daily"`` for ``daily_usd``, or ``"task"`` for a ``[limits.tasks]`` cap.
        spent_usd: What today's (UTC) ledger records add up to for that scope.
        cap_usd: The cap that was reached.
    """

    def __init__(self, task: str, scope: str, spent_usd: float, cap_usd: float) -> None:
        """Builds the error and its one-line message.

        Args:
            task: The task that was refused.
            scope: ``"daily"`` or ``"task"``.
            spent_usd: Today's spending for that scope.
            cap_usd: The cap that was reached.
        """
        self.task = task
        self.scope = scope
        self.spent_usd = spent_usd
        self.cap_usd = cap_usd
        if scope == "task":
            what, key = f"Daily cap for task {task!r}", f"[limits.tasks] {task}"
        else:
            what, key = "Daily spending cap", "[limits] daily_usd"
        super().__init__(
            f"{what} reached: ${spent_usd:.4f} spent today (UTC) of ${cap_usd:.2f}; "
            f"{task!r} was not sent to any model. Raise {key} in config/llm.toml "
            "or wait until 00:00 UTC."
        )


@dataclass(frozen=True)
class _Candidate:
    """One model of a route that can be called, with what is needed to price and record it."""

    alias: str
    model_id: str
    provider: str
    cfg: ModelConfig | None
    model: Model


class LLM:
    """Routes tasks to models, with fallbacks, validated output and a cost ledger.

    Attributes:
        config: The validated ``config/llm.toml``.
        ledger_path: JSON Lines file that records each call, or ``None`` to record nothing.
    """

    def __init__(
        self,
        config: LLMConfig,
        *,
        keys: dict[str, SecretStr | None],
        ledger_path: Path | None,
        model_override: Model | None = None,
    ) -> None:
        """Creates a gateway from already-loaded parts; most callers use `LLM.load`.

        Args:
            config: The validated config.
            keys: API key (or ``None``) by provider name.
            ledger_path: Cost ledger file, or ``None`` to record nothing.
            model_override: A model that serves every task, bypassing routes and keys (tests).
        """
        self.config = config
        self.ledger_path = ledger_path
        self._keys = keys
        self._override = model_override
        self._on_call: Callable[[ledger.UsageRecord, object], None] | None = None

    @classmethod
    def load(cls, config_path: Path | None = None, *, model_override: Model | None = None) -> LLM:
        """Builds a gateway from ``config/llm.toml``, with keys from the environment or ``.env``.

        No network calls are made.

        Args:
            config_path: Config file; found with `find_config` when ``None``.
            model_override: A Pydantic AI model (e.g. ``TestModel``) that serves every task,
                without keys; calls are still written to the ledger with provider ``"test"``.

        Returns:
            The gateway.

        Raises:
            ConfigError: No config file was found, or it is unreadable or invalid.
        """
        path = config_path or find_config()
        root = path.resolve().parent.parent
        config = LLMConfig.from_toml(path)
        files = env_files(root)
        keys = {name: resolve_api_key(p.api_key_env, files) for name, p in config.providers.items()}
        for key in keys.values():
            if key is not None:
                hide_secret(key)
        ledger_path = config.ledger.path
        if ledger_path is not None and not ledger_path.is_absolute():
            ledger_path = root / ledger_path
        return cls(config, keys=keys, ledger_path=ledger_path, model_override=model_override)

    def has_key(self, provider: str) -> bool:
        """Whether a provider's API key is set.

        Args:
            provider: Provider name from the config.

        Returns:
            ``True`` when a non-blank key was found.
        """
        return self._keys.get(provider) is not None

    def for_evaluation(
        self, on_call: Callable[[ledger.UsageRecord, object], None], *, model: str | None = None
    ) -> LLM:
        """Returns a gateway like this one that reports each successful call, to judge its answer.

        Its calls are as real as any other: billed, in the ledger and held to the caps.

        Args:
            on_call: Gets the usage record and the validated output of each call.
            model: Alias of the one model that serves every task, without fallbacks; ``None``
                keeps the routes.

        Returns:
            The new gateway; this one does not change.

        Raises:
            ConfigError: ``model`` is not in the config.
        """
        config = self.config
        if model is not None:
            if model not in config.models:
                known = ", ".join(config.models)
                raise ConfigError(f"Unknown model {model!r}; config/llm.toml has: {known}.")
            config = config.model_copy(update={"routes": {task: [model] for task in config.routes}})
        llm = LLM(
            config, keys=self._keys, ledger_path=self.ledger_path, model_override=self._override
        )
        llm._on_call = on_call
        return llm

    def generate(
        self,
        task: str,
        *,
        instructions: str,
        prompt: str,
        output_type: type[T],
        output_retries: int = 1,
        reference: str | None = None,
    ) -> T:
        """Asks the models routed to ``task`` for one validated ``output_type`` object.

        Models whose provider has no key are skipped; on a model failure, or when a request
        takes longer than the route's ``[timeouts]`` limit, the next one runs.
        Invalid output is sent back to the model with the validation errors, up to
        ``output_retries`` times.

        Args:
            task: Task name used to pick the route, e.g. ``"video_script"``.
            instructions: System instructions.
            prompt: The user prompt.
            output_type: Pydantic model (or other type) the reply must validate as.
            output_retries: How many times to re-ask after invalid output.
            reference: What the call is for, as ``kind:id`` (e.g. ``"lead:3"``). It is kept
                on the ledger line, never sent to a model. Pass an id, never personal data.

        Returns:
            The validated output.

        Raises:
            ValueError: ``reference`` is not of the form ``kind:id``; no model is called.
            BudgetExceeded: A daily cap in ``[limits]`` is reached; no model is called.
            NoProviderAvailable: No model on the route has an API key.
            LLMError: Every model failed, or no valid output came back.
        """
        if reference is not None and not _REFERENCE.fullmatch(reference):
            raise ValueError("reference must be a kind and an id, such as 'lead:3'")
        output, _ = self._run(task, instructions, prompt, output_type, output_retries, reference)
        return output

    def ping(self, task: str = DEFAULT_ROUTE) -> tuple[str, ledger.UsageRecord]:
        """Sends one tiny request through ``task``'s route to check that its keys work.

        This is a real call: the provider bills it, and it is written to the ledger and
        counted against the ``[limits]`` caps like any other call.

        Args:
            task: Task whose route is tried; unknown tasks use the default route.

        Returns:
            The model's reply and the ledger record (model, tokens, cost, seconds).

        Raises:
            BudgetExceeded: A daily cap in ``[limits]`` is reached; no model is called.
            NoProviderAvailable: No model on the route has an API key.
            LLMError: Every model failed.
        """
        return self._run(task, PING_INSTRUCTIONS, PING_PROMPT, str, 0)

    def _run(
        self,
        task: str,
        instructions: str,
        prompt: str,
        output_type: type[T],
        output_retries: int,
        reference: str | None = None,
    ) -> tuple[T, ledger.UsageRecord]:
        """Runs one routed call and records it; see `generate` for the arguments and errors.

        Returns:
            The validated output and its ledger record.
        """
        self.check_budget(task)
        candidates = self._candidates(task)
        model: Model
        output: OutputSpec[T]
        if len(candidates) == 1:
            model = candidates[0].model
            cfg = candidates[0].cfg
            output = output_spec(output_type, cfg.output) if cfg is not None else output_type
        else:
            # Each model's profile carries its own output mode, so the plain type is passed.
            model = FallbackModel(*(c.model for c in candidates), fallback_on=FALLBACK_ON)
            output = output_type
        limit = self.config.timeout(task)
        agent = Agent(
            model,
            output_type=output,
            instructions=instructions,
            retries={"output": output_retries},
            # request_timeout is the limit: one clock per model over all SDK retries. timeout only
            # keeps the SDK's own limit of one attempt (10 minutes) from ending a longer one early.
            model_settings=ModelSettings(request_timeout=limit, timeout=limit),
        )
        started = time.monotonic()
        try:
            result = agent.run_sync(prompt)
        except FallbackExceptionGroup as e:
            details = "\n  ".join(f"{type(x).__name__}: {x}" for x in e.exceptions)
            raise LLMError(f"Every model for {task!r} failed:\n  {details}") from e
        except (AgentRunError, UserError) as e:
            names = ", ".join(c.alias for c in candidates)
            raise LLMError(f"{task!r} failed ({names}): {type(e).__name__}: {e}") from e
        seconds = time.monotonic() - started

        served = _served_by(result.response, candidates)
        usage = result.usage
        cost = _run_cost(result.new_messages(), candidates)
        record = ledger.UsageRecord(
            task=task,
            model=served.alias,
            model_id=served.model_id,
            provider=served.provider,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_read_tokens=usage.cache_read_tokens,
            cost_usd=cost,
            seconds=round(seconds, 3),
            reference=reference,
        )
        logger.info(
            "%s: %s %d+%d tok, $%.5f, %.1fs",
            task,
            served.alias,
            record.input_tokens,
            record.output_tokens,
            record.cost_usd,
            record.seconds,
        )
        if self.ledger_path is not None:
            try:
                ledger.append(self.ledger_path, record)
            except OSError as e:
                # The provider has already billed this call; losing the answer as well would
                # charge the operator twice for a retry, so the output is still returned.
                logger.error(
                    "Could not write the cost ledger %s (%s): this %s call ($%.5f) is not "
                    "recorded, so spending caps and usage totals will undercount it",
                    self.ledger_path,
                    e,
                    task,
                    record.cost_usd,
                )
        if self._on_call is not None:
            self._on_call(record, result.output)
        return result.output, record

    def check_budget(self, task: str) -> None:
        """Checks today's (UTC) ledger spending against the ``[limits]`` caps.

        The check runs before a call, so the call that crosses a cap still completes; the
        next one is refused.

        Args:
            task: Task name about to be called.

        Raises:
            BudgetExceeded: Today's spending has reached ``daily_usd`` or the task's cap.
            LedgerError: A ledger line that is not the last one cannot be parsed.
        """
        limits = self.config.limits
        if not limits.enabled or self.ledger_path is None:
            return
        records = ledger.on_day(ledger.read(self.ledger_path), ledger.today())
        if limits.daily_usd is not None:
            total = ledger.spent(records)
            if total >= limits.daily_usd:
                raise BudgetExceeded(task, "daily", total, limits.daily_usd)
        task_cap = limits.tasks.get(task)
        if task_cap is not None:
            task_total = ledger.spent(records, task=task)
            if task_total >= task_cap:
                raise BudgetExceeded(task, "task", task_total, task_cap)

    def _candidates(self, task: str) -> list[_Candidate]:
        """Returns the callable models for ``task`` in route order.

        Raises:
            NoProviderAvailable: No model on the route has an API key.
        """
        if self._override is not None:
            name = self._override.model_name
            return [_Candidate(name, name, TEST_PROVIDER, None, self._override)]
        candidates: list[_Candidate] = []
        skipped: list[str] = []
        for cfg in self.config.route(task):
            provider: ProviderConfig = self.config.providers[cfg.provider]
            key = self._keys.get(provider.name)
            if key is None:
                skipped.append(f"{cfg.alias}: no key in ${provider.api_key_env}")
                continue
            candidates.append(
                _Candidate(cfg.alias, cfg.id, provider.name, cfg, build_model(cfg, provider, key))
            )
        if not candidates:
            raise NoProviderAvailable(
                f"No API key set for any model routed to {task!r}. Add a key to .env:\n  "
                + "\n  ".join(skipped)
            )
        return candidates


def _served_by(response: ModelResponse, candidates: list[_Candidate]) -> _Candidate:
    """Works out which candidate produced ``response`` from the model name it reports."""
    if len(candidates) == 1:
        return candidates[0]
    name = response.model_name or ""
    for c in candidates:
        if name == c.model.model_name:
            return c
    # Providers may report a dated or prefixed variant of the requested id.
    for c in candidates:
        if c.model.model_name in name:
            return c
    logger.warning(
        "Could not tell which model answered (%r); recording %s.", name, candidates[0].alias
    )
    return candidates[0]


def _number(value: object) -> float | None:
    """Returns ``value`` as a float if it is a JSON number (not a bool), else ``None``."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    return None


def _reported_cost(response: ModelResponse) -> float | None:
    """Returns the charge the provider reported for one response, if it carries one.

    Reads ``provider_details["cost"]`` (what OpenRouter puts there from ``usage.cost``). With a
    BYOK key OpenRouter's ``cost`` is only its own fee and the upstream provider bills the
    inference to that key, so ``upstream_inference_cost`` is added, as Pydantic AI does for
    ``usage.cost``.
    """
    details = response.provider_details or {}
    cost = _number(details.get("cost"))
    if cost is None:
        return None
    if details.get("is_byok") is True:
        upstream = _number(details.get("upstream_inference_cost"))
        if upstream is not None:
            cost += upstream
    return cost


def _response_cost(response: ModelResponse, candidates: list[_Candidate]) -> float:
    """Returns the cost of one response: the reported charge, else its config price.

    The config price is that of the model that produced this response (`_served_by`),
    applied to this response's own token usage; a model with no config (an override)
    costs ``0.0``.
    """
    reported = _reported_cost(response)
    if reported is not None:
        return reported
    cfg = _served_by(response, candidates).cfg
    if cfg is None:
        return 0.0
    usage = response.usage
    return cfg.price.cost(usage.input_tokens, usage.output_tokens, usage.cache_read_tokens)


def _run_cost(messages: Sequence[ModelMessage], candidates: list[_Candidate]) -> float:
    """Returns the cost of a whole run: the sum of the cost of every response.

    A run makes one request per model response (output retries add more, and with a
    fallback model the responses may come from different models), so each response is
    priced on its own by `_response_cost` and the results are summed.
    """
    return sum(
        (_response_cost(m, candidates) for m in messages if isinstance(m, ModelResponse)),
        start=0.0,
    )
