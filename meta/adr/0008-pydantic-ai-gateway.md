# ADR-0008: Pydantic AI replaces the hand-written gateway internals

- **Status:** accepted
- **Date:** 2026-12-16
- **Supersedes:** the implementation part of [ADR-0002](0002-provider-agnostic-llm-gateway.md) (its config-driven routing decision stays); the parsing and retry mechanics of [ADR-0005](0005-json-output-strategy.md)

## Context

`outreel-llm` 0.1 wraps the Anthropic and OpenAI SDKs by hand: two provider adapters, a fallback loop, a JSON extractor (strip code fences, find the outer object), a top-level key/type check and a corrective retry. It works, but every part of it is code we maintain that a well-supported library already provides, and the shape check is shallow: nested errors are only caught later by domain code ([ADR-0005](0005-json-output-strategy.md)).

The owner decided to prefer community-standard libraries over hand-written code ([ADR-0009](0009-engineering-standards-and-tech-stack.md)). Pydantic AI (by the Pydantic team) offers, under one typed API: an Anthropic model built on the official `anthropic` SDK, an OpenAI-compatible chat model with a configurable base URL (OpenRouter, DeepSeek, local servers), a fallback model that tries a list of models in order, structured output validated against a Pydantic model with automatic corrective retries, usage counters per run, and test models (`TestModel`, `FunctionModel`) that need no network or key.

What ADR-0002 got right, and must not change: callers name a **task**; `config/llm.toml` is the only place that names providers, models, prices and routes; the first model in a route with a key wins and failures fall through; every call lands in a cost ledger.

## Decision

`outreel-llm` keeps its role and its config file, and delegates the model calls to Pydantic AI (`pydantic-ai-slim` with the `anthropic` and `openai` extras).

**Kept from ADR-0002**

- `config/llm.toml` stays the single source of providers, models, prices and task routes. Callers never name a provider or model.
- Per task, an ordered route; models whose provider has no key are skipped; on failure the next model runs.
- A JSONL cost ledger (one line per successful call: `task`, `model` alias, `model_id`, `provider`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cost_usd`, `seconds`, `at`), and the `outreel-llm check` / `outreel-llm usage --by task|model|provider` commands. Old ledger files stay readable.
- A clear `NoProviderAvailable` error that lists the environment variables to set when no model in the route has a key.

**Changed**

| Concern | 0.1 (hand-written) | Now |
|---|---|---|
| Config parsing | dataclasses + manual checks | Pydantic v2 models (`LLMConfig`, `ProviderConfig`, `ModelConfig`, `Price`) validated from the TOML; unknown keys rejected; routes checked against model aliases |
| Settings and keys | `python-dotenv` into `os.environ` | `pydantic-settings` (`OUTREEL_` prefix, `.env` support) for the config path and log level; provider keys resolved by the env var name in config (`api_key_env`), held as `SecretStr`, never logged |
| Claude | `anthropic.Anthropic` by hand | Pydantic AI's Anthropic model and provider (official `anthropic` SDK underneath), never an OpenAI-compatible shim |
| OpenAI-compatible APIs | `openai.OpenAI` by hand | Pydantic AI's OpenAI chat model with an OpenAI provider given `base_url` and `api_key` |
| Base URLs | passed explicitly | still passed explicitly from config for every provider, so `ANTHROPIC_BASE_URL` / `OPENAI_BASE_URL` left in the shell are never inherited |
| Fallback | hand-written loop | Pydantic AI's `FallbackModel` over the route's models that have a key |
| Structured output | parse + top-level check + one retry | `output_type=<Pydantic model>`; Pydantic validates the whole object, nested fields included; Pydantic AI re-asks on validation errors (`output_retries`, default 1) |
| Output mode per model | a `json` key with `"schema"` \| `"object"` \| `"prompt"` | `output = "native" \| "tool" \| "prompted"` mapped to Pydantic AI's `NativeOutput`, `ToolOutput`, `PromptedOutput` (the cheapest providers keep working with `prompted`) |
| Usage | read from each SDK's response | read from the Pydantic AI run's usage; cost computed from `config/llm.toml` prices; a provider-reported charge (OpenRouter) is used when the response exposes it |
| Logging | `print` to stderr | stdlib `logging` (see ADR-0009) |

**Public API** (the only surface apps may use):

```python
from outreel_llm import LLM, LLMError, NoProviderAvailable

llm = LLM.load()  # config/llm.toml + settings; no network
script = llm.generate(  # -> an instance of output_type, fully validated
    "video_script",
    instructions=SYSTEM,
    prompt=brief_text,
    output_type=ScriptDraft,  # any Pydantic model
)
```

For tests, `LLM` accepts a Pydantic AI model override (e.g. `TestModel` or `FunctionModel`) that serves every task, so callers are tested without network, keys or cost. Provider-specific settings that Pydantic AI exposes (Anthropic effort/thinking, OpenAI-compatible `extra_body`) stay optional per model in config; a setting the library cannot express is removed from config and docs rather than worked around with private APIs.

Agents remain **pipelines** with LLM calls at fixed points (ADR-0002); Pydantic AI's tool-calling agent loop is not used for open-ended autonomy.

## Alternatives considered

| Option | Why not |
|---|---|
| Keep the hand-written gateway | Works, but we own parsing, retries, fallbacks and SDK churn; validation is shallow |
| LiteLLM | Large surface, OpenAI-shaped API for Claude (an OpenAI shim, which we rejected), weaker typing of structured output |
| LangChain | Heavy abstraction stack for a few fixed-point calls; harder to type-check and to reason about cost |
| Instructor | Good structured output, but no model fallback, usage aggregation or test models; we would still hand-write the router |
| Official SDKs only, Pydantic for parsing | Removes the JSON extractor but keeps two adapters, the fallback loop and the retry logic in our code |

## Consequences

- Less of our own code: the gateway becomes config models, a model factory, a thin ledger and a CLI.
- Structured output is validated end to end by Pydantic; domain models double as output schemas.
- Unit tests use Pydantic AI test models instead of hand-made fake providers.
- New dependency with a fast release cadence; we pin through `uv.lock` and let Dependabot propose upgrades (ADR-0009). Code must be checked against the installed version's API, not memory.
- `config/llm.toml` changes once: `json` becomes `output` with the values above; `anthropic_fallbacks` (an Anthropic server-side beta) goes away unless Pydantic AI supports it, since `FallbackModel` covers fallbacks.
- If Pydantic AI does not expose OpenRouter's reported charge, the ledger uses the config price estimate and FR-L6 is marked in progress until it does. (Update: Pydantic AI's `OpenRouterModel` exposes it; OpenRouter providers now use `kind = "openrouter"` and FR-L6 is done.)
