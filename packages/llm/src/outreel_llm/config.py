"""Typed view of ``config/llm.toml``: providers, models, prices, routes, ledger and limits."""

from __future__ import annotations

import tomllib
from pathlib import Path
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from .settings import SettingsError, load_settings

CONFIG_NAME = Path("config") / "llm.toml"
"""Where the config file lives, relative to the repository root."""

DEFAULT_ROUTE = "default"
"""The route used for tasks that have no route of their own."""

OutputMode = Literal["native", "tool", "prompted"]
"""How a model is asked for structured output (see ADR-0008)."""

ProviderKind = Literal["anthropic", "openai", "openrouter"]
"""API style of a provider: the Anthropic Messages API, an OpenAI-compatible chat API, or
OpenRouter (OpenAI-compatible, plus the charge it reports for each call)."""


class ConfigError(ValueError):
    """``config/llm.toml`` is missing, unreadable, not valid TOML or does not match the schema.

    The message is one line that names the file and the problem, ready to show to a user.
    """


def _summarise(error: ValidationError) -> str:
    """Formats validation errors as ``location: message`` items on one line.

    Args:
        error: The Pydantic validation error.

    Returns:
        E.g. ``"2 validation errors: models.cheap.output: Input should be 'native', ...; ..."``.
    """
    items = []
    for err in error.errors():
        message = err["msg"].removeprefix("Value error, ")
        location = ".".join(str(part) for part in err["loc"])
        items.append(f"{location}: {message}" if location else message)
    count = len(items)
    noun = "validation error" if count == 1 else "validation errors"
    return f"{count} {noun}: " + "; ".join(items)


class _Strict(BaseModel):
    """Base for config tables: unknown keys are errors, values are immutable."""

    model_config = ConfigDict(extra="forbid", frozen=True)


class Price(_Strict):
    """Model price in USD per million tokens.

    Attributes:
        input: Price of one million uncached input tokens.
        output: Price of one million output tokens.
        cache_read: Price of one million cache-read input tokens; ``None`` means the input price.
    """

    input: float = Field(default=0.0, ge=0)
    output: float = Field(default=0.0, ge=0)
    cache_read: float | None = Field(default=None, ge=0)

    def cost(self, input_tokens: int, output_tokens: int, cache_read_tokens: int = 0) -> float:
        """Returns the USD cost of one call.

        Args:
            input_tokens: All input tokens, including the cache-read ones.
            output_tokens: Output tokens.
            cache_read_tokens: The part of ``input_tokens`` read from the prompt cache.

        Returns:
            The cost in USD.
        """
        cache_rate = self.cache_read if self.cache_read is not None else self.input
        uncached = max(0, input_tokens - cache_read_tokens)
        return (
            uncached * self.input + cache_read_tokens * cache_rate + output_tokens * self.output
        ) / 1e6


class ProviderConfig(_Strict):
    """One ``[providers.<name>]`` table.

    Attributes:
        name: Provider name used by models, e.g. ``"openrouter"``; filled from the table key.
        kind: API style: ``"anthropic"``, ``"openai"`` (any OpenAI-compatible API) or
            ``"openrouter"`` (OpenRouter; its reported charge goes to the ledger).
        base_url: API base URL; always passed to the client so nothing is inherited from the shell.
        api_key_env: Name of the environment variable that holds the API key.
        headers: Extra HTTP headers sent with every request.
    """

    name: str
    kind: ProviderKind
    base_url: str
    api_key_env: str
    headers: dict[str, str] = Field(default_factory=dict)


class ModelConfig(_Strict):
    """One ``[models.<alias>]`` table.

    Attributes:
        alias: Name used in routes, e.g. ``"deepseek-flash"``; filled from the table key.
        provider: Name of the provider that serves the model.
        id: The provider's model id.
        price: Token prices used for the cost ledger.
        output: Structured output mode: ``"native"``, ``"tool"`` or ``"prompted"``.
        max_tokens: Output token limit per request.
        effort: Anthropic effort level (Anthropic models only).
        extra_body: Extra JSON fields sent with every request, e.g. OpenRouter routing options.
    """

    alias: str
    provider: str
    id: str
    price: Price = Field(default_factory=Price)
    output: OutputMode = "native"
    max_tokens: int = Field(default=8000, gt=0)
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    extra_body: dict[str, Any] = Field(default_factory=dict)


class LedgerConfig(_Strict):
    """The ``[ledger]`` table.

    Attributes:
        path: JSON Lines file for the cost ledger, relative to the repository root;
            ``None`` disables it.
    """

    path: Path | None = None


class LimitsConfig(_Strict):
    """The ``[limits]`` table: daily spending caps in USD, per UTC calendar day.

    Attributes:
        daily_usd: Cap on the total cost of all calls today; ``None`` means no cap.
        tasks: Cap on today's cost of calls for one task, by task name.
    """

    daily_usd: float | None = Field(default=None, gt=0)
    tasks: dict[str, Annotated[float, Field(gt=0)]] = Field(default_factory=dict)

    @property
    def enabled(self) -> bool:
        """Whether any cap is set."""
        return self.daily_usd is not None or bool(self.tasks)


Seconds = Annotated[float, Field(gt=0, allow_inf_nan=False)]
"""A positive, finite number of seconds."""


class TimeoutsConfig(_Strict):
    """The ``[timeouts]`` table: how long one request to one model may take, in seconds.

    Attributes:
        request_seconds: Limit for every request. The default leaves room for a reply of
            ``max_tokens`` (8000) at about 45 tokens per second.
        tasks: Limit for the requests of one task's route, by task name.
    """

    request_seconds: Seconds = 180.0
    tasks: dict[str, Seconds] = Field(default_factory=dict)


class LLMConfig(_Strict):
    """The whole ``config/llm.toml`` file, validated.

    Attributes:
        providers: Providers by name.
        models: Models by alias.
        routes: Ordered model aliases by task name; ``"default"`` is required.
        ledger: Where the cost ledger is written.
        limits: Daily spending caps, checked against the ledger before each call.
        timeouts: Time limits for requests; without the table the defaults apply.
    """

    providers: dict[str, ProviderConfig]
    models: dict[str, ModelConfig]
    routes: dict[str, list[str]]
    ledger: LedgerConfig = Field(default_factory=LedgerConfig)
    limits: LimitsConfig = Field(default_factory=LimitsConfig)
    timeouts: TimeoutsConfig = Field(default_factory=TimeoutsConfig)

    @model_validator(mode="before")
    @classmethod
    def _fill_names(cls, data: Any) -> Any:
        """Copies each table key into the table as its ``name`` / ``alias``."""
        if not isinstance(data, dict):
            return data
        data = dict(data)
        for key, field in (("providers", "name"), ("models", "alias")):
            tables = data.get(key)
            if isinstance(tables, dict):
                data[key] = {
                    k: ({field: k, **v} if isinstance(v, dict) else v) for k, v in tables.items()
                }
        return data

    @model_validator(mode="after")
    def _check_references(self) -> Self:
        """Checks that models name known providers and routes name known models."""
        for alias, model in self.models.items():
            if model.provider not in self.providers:
                raise ValueError(f"model {alias!r}: unknown provider {model.provider!r}")
        for task, aliases in self.routes.items():
            if not aliases:
                raise ValueError(f"route {task!r} is empty")
            for alias in aliases:
                if alias not in self.models:
                    raise ValueError(f"route {task!r}: unknown model {alias!r}")
        if DEFAULT_ROUTE not in self.routes:
            raise ValueError(f"config needs a routes.{DEFAULT_ROUTE} entry")
        if self.limits.enabled and self.ledger.path is None:
            raise ValueError("limits need a ledger: set [ledger] path")
        # A cap on a misspelled task would never apply, so caps must name a configured route.
        unknown = sorted(set(self.limits.tasks) - set(self.routes))
        if unknown:
            raise ValueError(
                f"limits.tasks: no route for {', '.join(map(repr, unknown))}; "
                "a task cap needs a [routes] entry with the same name"
            )
        unknown = sorted(set(self.timeouts.tasks) - set(self.routes))
        if unknown:
            raise ValueError(
                f"timeouts.tasks: no route for {', '.join(map(repr, unknown))}; "
                "a task time limit needs a [routes] entry with the same name"
            )
        return self

    @classmethod
    def from_toml(cls, path: Path) -> LLMConfig:
        """Reads and validates a config file.

        Args:
            path: The TOML file.

        Returns:
            The validated config.

        Raises:
            ConfigError: The file cannot be read, is not valid TOML or does not match the
                schema; the message names the file and, for TOML errors, the line.
        """
        try:
            text = path.read_text(encoding="utf-8")
        except FileNotFoundError as e:
            raise ConfigError(f"Config file {path} does not exist.") from e
        except (OSError, UnicodeDecodeError) as e:
            raise ConfigError(f"Cannot read config file {path}: {e}") from e
        try:
            data = tomllib.loads(text)
        except tomllib.TOMLDecodeError as e:
            raise ConfigError(f"Invalid config file {path}: TOML syntax error: {e}") from e
        try:
            return cls.model_validate(data)
        except ValidationError as e:
            raise ConfigError(f"Invalid config file {path}: {_summarise(e)}") from e

    def route(self, task: str) -> list[ModelConfig]:
        """Returns the models routed to ``task`` in order, or the default route's.

        Args:
            task: Task name, e.g. ``"video_script"``.

        Returns:
            The models to try, first to last.
        """
        aliases = self.routes.get(task) or self.routes[DEFAULT_ROUTE]
        return [self.models[a] for a in aliases]

    def timeout(self, task: str) -> float:
        """Returns the time limit for each request made for ``task``.

        Args:
            task: Task name; like in `route`, one without a route of its own is treated as
                the default route.

        Returns:
            Seconds: the route's own limit if it has one, else ``timeouts.request_seconds``.
        """
        name = task if task in self.routes else DEFAULT_ROUTE
        return self.timeouts.tasks.get(name, self.timeouts.request_seconds)


def find_config(start: Path | None = None) -> Path:
    """Finds ``config/llm.toml``.

    Uses ``OUTREEL_LLM_CONFIG`` (environment or ``.env``) if set, otherwise searches ``start``
    and its parents.

    Args:
        start: Folder to start searching from; defaults to the working directory.

    Returns:
        The path of the config file.

    Raises:
        ConfigError: No config file was found, or an ``OUTREEL_*`` setting is invalid.
    """
    try:
        override = load_settings().llm_config
    except SettingsError as e:
        raise ConfigError(str(e)) from e
    if override is not None:
        return override
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / CONFIG_NAME).exists():
            return folder / CONFIG_NAME
    raise ConfigError(
        f"Could not find {CONFIG_NAME} in {here} or its parents; set OUTREEL_LLM_CONFIG."
    )
