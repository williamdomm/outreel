"""The `LLM` gateway: task routes, fallbacks, structured output and the cost ledger."""

from __future__ import annotations

import logging
import time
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
from pydantic_ai.messages import ModelResponse
from pydantic_ai.models import Model
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.output import OutputSpec

from . import ledger
from .config import LLMConfig, ModelConfig, ProviderConfig, find_config
from .models import build_model, output_spec
from .settings import env_files, resolve_api_key

logger = logging.getLogger(__name__)

T = TypeVar("T")

TEST_PROVIDER = "test"
"""Provider name recorded in the ledger for calls served by a model override."""

FALLBACK_ON = (ModelAPIError, ContentFilterError, OutputTokenLimitExceeded)
"""Model failures that move a route on to its next model: API errors, refusals, cut-off output."""


class LLMError(RuntimeError):
    """An LLM call failed: every model errored, or no valid output came back."""


class NoProviderAvailable(LLMError):  # noqa: N818 -- public name kept for API stability.
    """No model routed to the task has an API key set."""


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
            FileNotFoundError: No config file was found.
            pydantic.ValidationError: The config is invalid.
        """
        path = config_path or find_config()
        root = path.resolve().parent.parent
        config = LLMConfig.from_toml(path)
        files = env_files(root)
        keys = {name: resolve_api_key(p.api_key_env, files) for name, p in config.providers.items()}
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

    def generate(
        self,
        task: str,
        *,
        instructions: str,
        prompt: str,
        output_type: type[T],
        output_retries: int = 1,
    ) -> T:
        """Asks the models routed to ``task`` for one validated ``output_type`` object.

        Models whose provider has no key are skipped; on a model failure the next one runs.
        Invalid output is sent back to the model with the validation errors, up to
        ``output_retries`` times.

        Args:
            task: Task name used to pick the route, e.g. ``"video_script"``.
            instructions: System instructions.
            prompt: The user prompt.
            output_type: Pydantic model (or other type) the reply must validate as.
            output_retries: How many times to re-ask after invalid output.

        Returns:
            The validated output.

        Raises:
            NoProviderAvailable: No model on the route has an API key.
            LLMError: Every model failed, or no valid output came back.
        """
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
        agent = Agent(
            model,
            output_type=output,
            instructions=instructions,
            retries={"output": output_retries},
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
        cost = _reported_cost(result.response)
        if cost is None:
            cost = (
                served.cfg.price.cost(
                    usage.input_tokens, usage.output_tokens, usage.cache_read_tokens
                )
                if served.cfg is not None
                else 0.0
            )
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
            ledger.append(self.ledger_path, record)
        return result.output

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


def _reported_cost(response: ModelResponse) -> float | None:
    """Returns the charge the provider reported for the call, if the response carries one."""
    reported = (response.provider_details or {}).get("cost")
    if isinstance(reported, int | float) and not isinstance(reported, bool):
        return float(reported)
    return None
