"""Builds Pydantic AI models from ``config/llm.toml`` entries.

Base URLs and API keys are always passed explicitly, so ``ANTHROPIC_BASE_URL``,
``OPENAI_BASE_URL``, ``OPENROUTER_API_KEY`` or keys left in the shell never change where
requests go or which key is sent.
"""

from __future__ import annotations

from typing import TypeVar

from pydantic import SecretStr
from pydantic_ai import NativeOutput, PromptedOutput, ToolOutput
from pydantic_ai.models import Model
from pydantic_ai.models.anthropic import AnthropicModel, AnthropicModelSettings
from pydantic_ai.models.openai import OpenAIChatModel, OpenAIChatModelSettings
from pydantic_ai.models.openrouter import OpenRouterModel, OpenRouterModelSettings
from pydantic_ai.output import OutputSpec
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.providers.anthropic import AnthropicProvider
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.providers.openrouter import OpenRouterProvider
from pydantic_ai.settings import ModelSettings

from .config import ModelConfig, OutputMode, ProviderConfig

T = TypeVar("T")


def model_settings(model: ModelConfig, provider: ProviderConfig) -> ModelSettings:
    """Returns the per-request settings a model's config asks for.

    Args:
        model: The model's config.
        provider: The config of the provider that serves it.

    Returns:
        Settings with ``max_tokens`` and, where configured, ``extra_body``,
        ``extra_headers`` and the Anthropic effort level. OpenRouter requests also ask for
        usage accounting, so the response reports what the call cost.
    """
    settings: ModelSettings
    if provider.kind == "anthropic":
        anthropic = AnthropicModelSettings(max_tokens=model.max_tokens)
        if model.effort is not None:
            anthropic["anthropic_effort"] = model.effort
        settings = anthropic
    elif provider.kind == "openrouter":
        # Ask for usage accounting so the reply's `usage` carries the charge (`usage.cost`).
        settings = OpenRouterModelSettings(
            max_tokens=model.max_tokens, openrouter_usage={"include": True}
        )
    else:
        settings = OpenAIChatModelSettings(max_tokens=model.max_tokens)
    if model.extra_body:
        settings["extra_body"] = model.extra_body
    if provider.headers:
        settings["extra_headers"] = dict(provider.headers)
    return settings


def build_model(model: ModelConfig, provider: ProviderConfig, api_key: SecretStr) -> Model:
    """Builds the Pydantic AI model for one configured model.

    Args:
        model: The model's config.
        provider: The config of the provider that serves it.
        api_key: The provider's API key.

    Returns:
        An Anthropic model for ``kind = "anthropic"``, an OpenRouter model (which reads the
        charge OpenRouter reports) for ``kind = "openrouter"``, an OpenAI chat model otherwise.
        Its profile makes ``model.output`` the default structured output mode.
    """
    settings = model_settings(model, provider)
    profile = ModelProfile(default_structured_output_mode=model.output)
    if provider.kind == "anthropic":
        return AnthropicModel(
            model.id,
            provider=AnthropicProvider(api_key=api_key, base_url=provider.base_url),
            profile=profile,
            settings=settings,
        )
    if provider.kind == "openrouter":
        return OpenRouterModel(
            model.id,
            provider=OpenRouterProvider(api_key=api_key, base_url=provider.base_url),
            profile=profile,
            settings=settings,
        )
    return OpenAIChatModel(
        model.id,
        provider=OpenAIProvider(base_url=provider.base_url, api_key=api_key),
        profile=profile,
        settings=settings,
    )


def output_spec(output_type: type[T], mode: OutputMode) -> OutputSpec[T]:
    """Wraps an output type in the Pydantic AI marker for an output mode.

    Args:
        output_type: The Pydantic model (or other type) the reply must validate as.
        mode: ``"native"``, ``"tool"`` or ``"prompted"``.

    Returns:
        ``NativeOutput``, ``ToolOutput`` or ``PromptedOutput`` around ``output_type``.
    """
    if mode == "native":
        return NativeOutput(output_type)
    if mode == "tool":
        return ToolOutput(output_type)
    return PromptedOutput(output_type)
