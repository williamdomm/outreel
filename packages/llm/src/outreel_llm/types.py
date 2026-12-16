from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Price:
    """USD per million tokens."""

    input: float = 0.0
    output: float = 0.0
    cache_read: float | None = None

    def cost(self, input_tokens: int, output_tokens: int, cache_read_tokens: int) -> float:
        cache_rate = self.cache_read if self.cache_read is not None else self.input
        uncached = max(0, input_tokens - cache_read_tokens)
        return (uncached * self.input + cache_read_tokens * cache_rate + output_tokens * self.output) / 1e6


@dataclass
class ProviderConfig:
    name: str
    kind: str  # "anthropic" | "openai"
    api_key_env: str
    base_url: str | None = None
    headers: dict[str, str] = field(default_factory=dict)


@dataclass
class ModelConfig:
    name: str  # alias used in routes, e.g. "deepseek-flash"
    provider: str
    id: str  # the provider's model id
    price: Price = field(default_factory=Price)
    json: str = "schema"  # schema | object | prompt: how to ask for JSON output
    max_tokens: int = 8000
    effort: str | None = None  # Anthropic output_config.effort
    anthropic_fallbacks: str | None = None  # e.g. "default" for server-side refusal fallback
    extra_body: dict = field(default_factory=dict)  # sent as-is to OpenAI-compatible APIs


@dataclass
class Completion:
    text: str
    task: str
    model: str  # alias
    model_id: str
    provider: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cost_usd: float = 0.0
    seconds: float = 0.0


class ProviderError(Exception):
    """A provider call failed in a way another provider might not (network, 5xx, rate limit, auth, refusal)."""
