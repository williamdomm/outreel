"""Provider adapters. Each turns (system, user, schema) into one API call and a Completion."""

from __future__ import annotations

import json
import os
import time

import anthropic
import openai

from .types import Completion, ModelConfig, ProviderConfig, ProviderError


class Provider:
    def __init__(self, cfg: ProviderConfig):
        self.cfg = cfg
        self.api_key = os.environ.get(cfg.api_key_env, "").strip()

    @property
    def available(self) -> bool:
        return bool(self.api_key)

    def complete(self, model: ModelConfig, task: str, system: str, user: str,
                 schema: dict | None, max_tokens: int | None) -> Completion:
        raise NotImplementedError


class AnthropicProvider(Provider):
    """Claude through the official Anthropic SDK."""

    def __init__(self, cfg: ProviderConfig):
        super().__init__(cfg)
        self._client = None

    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            # base_url is passed explicitly so an ANTHROPIC_BASE_URL left in the shell is not picked up by accident.
            self._client = anthropic.Anthropic(
                api_key=self.api_key,
                base_url=self.cfg.base_url or "https://api.anthropic.com",
                default_headers=self.cfg.headers or None,
            )
        return self._client

    def complete(self, model, task, system, user, schema, max_tokens):
        output_config: dict = {}
        if model.effort:
            output_config["effort"] = model.effort
        if schema is not None:
            output_config["format"] = {"type": "json_schema", "schema": schema}
        kwargs: dict = dict(
            model=model.id,
            max_tokens=max_tokens or model.max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        if output_config:
            kwargs["output_config"] = output_config

        started = time.monotonic()
        try:
            if model.anthropic_fallbacks:
                resp = self.client().beta.messages.create(
                    betas=["server-side-fallback-2026-07-01"], fallbacks=model.anthropic_fallbacks, **kwargs
                )
            else:
                resp = self.client().messages.create(**kwargs)
        except (anthropic.APIStatusError, anthropic.APIConnectionError) as e:
            raise ProviderError(f"{self.cfg.name}/{model.id}: {e}") from e

        if resp.stop_reason == "refusal":
            raise ProviderError(f"{self.cfg.name}/{model.id}: refused the request")
        if resp.stop_reason == "max_tokens":
            raise ProviderError(f"{self.cfg.name}/{model.id}: output cut off at max_tokens")

        u = resp.usage
        cache_read = getattr(u, "cache_read_input_tokens", 0) or 0
        cache_write = getattr(u, "cache_creation_input_tokens", 0) or 0
        input_tokens = u.input_tokens + cache_read + cache_write
        return Completion(
            text="".join(b.text for b in resp.content if b.type == "text"),
            task=task, model=model.name, model_id=model.id, provider=self.cfg.name,
            input_tokens=input_tokens, output_tokens=u.output_tokens, cache_read_tokens=cache_read,
            cost_usd=model.price.cost(input_tokens, u.output_tokens, cache_read),
            seconds=time.monotonic() - started,
        )


class OpenAICompatibleProvider(Provider):
    """Any OpenAI-style chat API: OpenRouter, DeepSeek, Together, a local server..."""

    def __init__(self, cfg: ProviderConfig):
        super().__init__(cfg)
        self._client = None

    def client(self) -> openai.OpenAI:
        if self._client is None:
            self._client = openai.OpenAI(
                api_key=self.api_key, base_url=self.cfg.base_url, default_headers=self.cfg.headers or None
            )
        return self._client

    def complete(self, model, task, system, user, schema, max_tokens):
        kwargs: dict = dict(
            model=model.id,
            max_tokens=max_tokens or model.max_tokens,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        )
        if schema is not None:
            if model.json == "schema":
                kwargs["response_format"] = {
                    "type": "json_schema",
                    "json_schema": {"name": "output", "strict": True, "schema": schema},
                }
            elif model.json == "object":
                kwargs["response_format"] = {"type": "json_object"}
            # "object" and "prompt" rely on the schema written into the prompt by the router.
        if model.extra_body:
            kwargs["extra_body"] = model.extra_body

        started = time.monotonic()
        try:
            resp = self.client().chat.completions.create(**kwargs)
        except (openai.APIStatusError, openai.APIConnectionError) as e:
            raise ProviderError(f"{self.cfg.name}/{model.id}: {e}") from e

        if not resp.choices:
            raise ProviderError(f"{self.cfg.name}/{model.id}: empty response")
        choice = resp.choices[0]
        if choice.finish_reason == "length":
            raise ProviderError(f"{self.cfg.name}/{model.id}: output cut off at max_tokens")

        u = resp.usage
        input_tokens = getattr(u, "prompt_tokens", 0) or 0
        output_tokens = getattr(u, "completion_tokens", 0) or 0
        details = getattr(u, "prompt_tokens_details", None)
        cache_read = (getattr(details, "cached_tokens", 0) or 0) if details else 0
        reported = (u.model_extra or {}).get("cost") if u is not None else None  # OpenRouter reports the real charge
        cost = float(reported) if reported is not None else model.price.cost(input_tokens, output_tokens, cache_read)
        return Completion(
            text=choice.message.content or "",
            task=task, model=model.name, model_id=model.id, provider=self.cfg.name,
            input_tokens=input_tokens, output_tokens=output_tokens, cache_read_tokens=cache_read,
            cost_usd=cost, seconds=time.monotonic() - started,
        )


KINDS = {"anthropic": AnthropicProvider, "openai": OpenAICompatibleProvider}


def make_provider(cfg: ProviderConfig) -> Provider:
    try:
        return KINDS[cfg.kind](cfg)
    except KeyError:
        raise ValueError(f"Provider {cfg.name}: unknown kind {cfg.kind!r} (use one of {sorted(KINDS)})") from None


def schema_hint(schema: dict) -> str:
    return "Reply with one JSON object only, no prose and no code fences, matching this JSON Schema:\n" + json.dumps(schema)
