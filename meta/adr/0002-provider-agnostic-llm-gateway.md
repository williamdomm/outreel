# ADR-0002: A provider-agnostic LLM gateway with config-driven routes

- **Status:** accepted; partially superseded by [ADR-0008](0008-pydantic-ai-gateway.md) (the two hand-written SDK adapters and fallback loop are replaced by Pydantic AI; config-driven task routing, fallbacks and the cost ledger stand)
- **Date:** 2026-12-16

## Context

LLM prices and quality shift month to month; providers have outages and sudden price changes. The operator wants to pick the cheapest model that is good enough for each task, and to switch between Claude, OpenRouter (DeepSeek and others) or any OpenAI-compatible API by changing keys, not code. Cost per lead must stay around a cent (NFR-1), and one provider's outage must not stop work (NFR-4).

## Decision

All LLM calls go through `outreel-llm`:

- Callers name a **task**; `config/llm.toml` maps each task to an **ordered list of models**.
- Two adapters cover the market: the official **Anthropic SDK** for Claude, and the official **OpenAI SDK with a custom base URL** for every OpenAI-compatible API (OpenRouter, DeepSeek, local servers).
- The first model whose key is present is used; provider errors fall through to the next.
- Every call is recorded in a ledger (tokens, cost, latency); provider-reported cost is preferred over estimates.
- Agents are **pipelines** with LLM calls at fixed points, not open-ended tool loops.

## Alternatives considered

| Option | Why not |
|---|---|
| Call one provider SDK directly from each feature | Lock-in; every switch is a code change |
| OpenRouter only (one API for everything) | Simple, but adds a middleman for Claude and loses Anthropic-specific features; kept as one provider among several |
| A third-party abstraction library (e.g. LiteLLM) | Large dependency surface for the two wire protocols we need; less control over fallbacks and cost accounting |
| Free-roaming tool-using agents | Unbounded token use, hard to predict cost or audit behaviour |

## Consequences

- Switching or mixing providers is a config edit; `outreel-llm check` shows what will run.
- Features that only one provider has must be optional per model (e.g. `effort`, `anthropic_fallbacks`, `extra_body`).
- Price tables in config can go stale; the ledger flags drift when provider-reported costs differ.
