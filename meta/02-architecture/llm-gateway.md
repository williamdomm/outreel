# LLM gateway (`packages/llm`)

## Interface

```python
from outreel_llm import LLM

llm = LLM.load()                                   # finds config/llm.toml, loads .env
result = llm.complete("task", system, user)        # -> Completion (text, tokens, cost, model…)
data = llm.json("task", system, user, schema)      # -> dict, shape-checked
```

Callers name a **task**, never a provider or model.

## Modules

| Module | Role |
|---|---|
| `types.py` | `Price`, `ProviderConfig`, `ModelConfig`, `Completion`, `ProviderError` |
| `providers.py` | `AnthropicProvider` (official Anthropic SDK), `OpenAICompatibleProvider` (official OpenAI SDK with a custom `base_url`) |
| `router.py` | Config loading, route resolution, fallback loop, JSON parsing and checks, ledger |
| `cli.py` | `outreel-llm check`, `outreel-llm usage --by task` (or `model`, `provider`) |

## Config model

```mermaid
classDiagram
    class Provider {
      name
      kind: anthropic | openai
      base_url
      api_key_env
    }
    class Model {
      alias
      id
      json: schema | object | prompt
      price(input, output, cache_read)
      effort
      extra_body
    }
    class Route {
      task
      models: ordered list
    }
    Provider "1" <-- "*" Model : served by
    Route "*" --> "*" Model : tries in order
```

## Fallback algorithm

```
for model in route(task) or route("default"):
    if provider(model) has no key: note and skip
    try: call provider
    except ProviderError: note and continue
    record usage; return result
raise NoProviderAvailable if nothing had a key, else ProviderError with every failure
```

`json()` wraps `complete()`: parse (strips code fences, finds the outer object), check required keys and their top-level types, and re-ask once with the error message.

## Adding a provider

- **OpenAI-compatible** (most providers, local servers): add `[providers.name]` with `kind = "openai"`, `base_url`, `api_key_env`. No code.
- **Different wire protocol:** subclass `Provider`, implement `complete()`, register it in `KINDS`.

## Cost accounting

`cost = (uncached_input × input + cache_read × cache_read_price + output × output) / 1e6`, unless the provider reports the charge itself (OpenRouter's `usage.cost`), which then wins. Every call appends one JSON line to the ledger with task, model, provider, tokens, cost, seconds and timestamp. Prompt text is not stored.

## Defaults (December 2026)

| Task | Route |
|---|---|
| `video_script`, `outreach_message` | DeepSeek V4.1 Flash (OpenRouter) → DeepSeek direct → Claude Opus 5.5 |
| `lead_score`, `reply_triage` | DeepSeek V4.1 Flash (OpenRouter) → DeepSeek direct → Claude Haiku 5.5 |
| `default` | DeepSeek V4.1 Flash (OpenRouter) → DeepSeek direct → Claude Sonnet 5.5 |

Why: [ADR-0003](../adr/0003-default-model-routes.md).
