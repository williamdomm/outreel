# LLM gateway (`packages/llm`)

Built on [Pydantic AI](https://ai.pydantic.dev/) ([ADR-0008](../adr/0008-pydantic-ai-gateway.md)); config-driven task routes as in [ADR-0002](../adr/0002-provider-agnostic-llm-gateway.md).

## Interface

```python
from pydantic import BaseModel

from outreel_llm import LLM, LLMError, NoProviderAvailable


class ScriptDraft(BaseModel):
    title: str
    scenes: list[str]


llm = LLM.load()  # finds config/llm.toml, resolves keys; no network
draft = llm.generate(  # -> ScriptDraft, fully validated
    "video_script",
    instructions="You write short video scripts.",
    prompt=brief_text,
    output_type=ScriptDraft,
)
```

Signatures: `LLM.load(config_path: Path | None = None, *, model_override: Model | None = None) -> LLM` and `LLM.generate(task: str, *, instructions: str, prompt: str, output_type: type[T], output_retries: int = 1) -> T`. `LLM.has_key(provider)` tells whether a provider's key was found. The package exports `LLM`, `BudgetExceeded`, `ConfigError`, `LLMError`, `LogLevel`, `NoProviderAvailable`, `UsageRecord` and `configure_logging`; apps use nothing else.

Callers name a **task**, never a provider or model. Failures raise `LLMError` (a `RuntimeError`) carrying every attempted model's error; `NoProviderAvailable` (a subclass) means no model on the route has a key and names the environment variables to set; `BudgetExceeded` (a subclass) means a daily spending cap is reached and no model was called (see [Spending caps](#spending-caps)). `LLM.load` raises `ConfigError` (a `ValueError`) when `config/llm.toml` is missing, unreadable, not valid TOML or fails validation; its message is one line naming the file and the problem (TOML line and column, or each validation error as `location: message`).

For tests, `LLM.load(model_override=TestModel())` (or a `FunctionModel`) serves every task without keys or network; calls are still written to the ledger with provider `test`.

## Modules

| Module | Role |
|---|---|
| `__init__.py` | The public surface: `LLM`, `BudgetExceeded`, `ConfigError`, `LLMError`, `LogFormat`, `LogLevel`, `NoProviderAvailable`, `UsageRecord`, `configure_logging`, `echo_error` |
| `config.py` | Pydantic v2 models of `config/llm.toml`: `LLMConfig`, `ProviderConfig`, `ModelConfig`, `Price`, `LedgerConfig`, `LimitsConfig`, `TimeoutsConfig`; unknown keys rejected; models checked against providers, routes against models, task caps and time limits against routes; `find_config()`; `ConfigError` for a missing or invalid file |
| `settings.py` | `Settings` (pydantic-settings, `OUTREEL_` prefix, `.env`): `llm_config`, `log_level` (a `LogLevel`), `log_format` (a `LogFormat`); `load_settings()` turns a bad value into a one-line `SettingsError`; `resolve_api_key()` reads the variable named by `api_key_env` from the environment, then the repository-root and working-directory `.env`, as a `SecretStr` |
| `models.py` | Model factory: `AnthropicModel` + `AnthropicProvider`, `OpenRouterModel` + `OpenRouterProvider`, or `OpenAIChatModel` + `OpenAIProvider`, each given `base_url` and `api_key` explicitly; per-model settings; output-mode mapping |
| `errors.py` | `LLMError`, the base error, in its own module so `ledger.py` can raise `LedgerError` without importing the gateway |
| `gateway.py` | `LLM`: `generate()` and `ping()` (a one-word connectivity call returning the reply and its `UsageRecord`), `for_evaluation()` (a copy that reports each call's record and output and can be pinned to one model; used by `outreel-agent eval`), spending-cap check (`check_budget`, `BudgetExceeded`), route resolution, `FallbackModel`, `Agent.run_sync`, which alias answered, cost, ledger, one INFO log line per call |
| `ledger.py` | `UsageRecord` (with its UTC `day`), the JSONL `append()` / `read()` (old rows stay readable; a damaged line raises `LedgerError`, a cut-short last line is skipped with a warning), `today()`, `on_day()` and `spent()` for the caps, `since()` and `group()` (`Totals` / `GroupTotals`) for `usage` |
| `log.py` | `LogLevel` (`DEBUG` … `CRITICAL`, any letter case) and `configure_logging()`: stdlib `logging` with `rich.logging.RichHandler` or, for `LogFormat.JSON`, `JsonFormatter` on stderr, used by the CLIs; `echo_error()` shows a command's error in the same format; `hide_secret()` registers a value JSON lines never show (the gateway registers every key) |
| `cli.py` | Typer app with a global `-v/--log-level` option (a `LogLevel`, any letter case; else `OUTREEL_LOG_LEVEL`): `outreel-llm check`, `outreel-llm usage --by task\|model\|provider [--today \| --since YYYY-MM-DD] [--json]`, `outreel-llm ping [TASK]` (one real, billed call through `LLM.ping`) |

## Config model

```mermaid
classDiagram
    class Provider {
      name
      kind: anthropic | openai | openrouter
      base_url
      api_key_env
      headers
    }
    class Model {
      alias
      id
      output: native | tool | prompted
      price(input, output, cache_read)
      max_tokens
      effort (Anthropic)
      extra_body
    }
    class Route {
      task
      models: ordered list
    }
    class Ledger {
      path
    }
    class LLMConfig {
      providers
      models
      routes (default required)
      ledger
      limits
      timeouts
    }
    Provider "1" <-- "*" Model : served by
    Route "*" --> "*" Model : tries in order
    LLMConfig *-- Provider
    LLMConfig *-- Model
    LLMConfig *-- Route
    LLMConfig *-- Ledger
```

Per-model settings map onto Pydantic AI model settings: `max_tokens` → `max_tokens`, `extra_body` → `extra_body`, provider `headers` → `extra_headers`, `effort` → `anthropic_effort`.

## Fallback algorithm

```
check_budget(task)   # today's (UTC) ledger cost >= [limits] cap -> raise BudgetExceeded, no call
                     # (a damaged ledger line -> raise LedgerError, no call)
models = route(task) or route("default")                  # ordered aliases from [routes]
models = [m for m in models if key(provider(m)) is set]   # no call is made to a model without a key
none  -> raise NoProviderAvailable (lists each skipped model and its env var)
one   -> Agent(build_model(m), output_type=NativeOutput | ToolOutput | PromptedOutput(output_type))
many  -> Agent(FallbackModel(*models, fallback_on=FALLBACK_ON), output_type=output_type)
         # each model's profile carries its own output mode (default_structured_output_mode)
         # both with request_timeout = timeouts.tasks[route] or timeouts.request_seconds
result = agent.run_sync(prompt)
alias  = the route model whose name matches result.response.model_name (exact, then substring)
log one INFO line; ledger.append(UsageRecord(...)) (an OSError -> log ERROR, keep going); return result.output
```

`FALLBACK_ON` is `ModelAPIError` (network, HTTP error, rate limit, time limit), `ContentFilterError` (refusal) and `OutputTokenLimitExceeded` (cut-off output): each moves `FallbackModel` to the next model. When every model fails, the `FallbackExceptionGroup` becomes one `LLMError` listing each model's error. Any other Pydantic AI run error (for example output that is still invalid after the retries) also becomes an `LLMError` naming the route's models.

## Time limits

`[timeouts]` in `config/llm.toml` is optional (FR-L10): `request_seconds` (default 180) for every task and `[timeouts.tasks]` for single routes; a task without a route uses the limit of `default`, as it uses its models. Values must be positive and finite, and a `[timeouts.tasks]` name needs a `[routes]` entry.

The limit is passed to the agent as Pydantic AI's `request_timeout`: one clock around one request to one model, over every attempt of the provider SDK (without it, an SDK waits up to 10 minutes per attempt and tries three times). When it runs out the request is cancelled and raises `ModelRequestTimeout`, a `ModelAPIError`, so the next model runs with a fresh clock; with no model left the caller gets an `LLMError`. A call can therefore take the limit times the number of models, and again for each corrective retry. A provider may still bill a request that was cancelled; like every failed request it is not in the ledger.

## Structured output and retries

`output_type` is a Pydantic model (or any type Pydantic AI accepts). The reply is validated by Pydantic as a whole object, nested fields included. On a validation error Pydantic AI sends the errors back to the model and asks again, up to `output_retries` times (default 1, passed as the agent's output retry budget). Invalid output is a retry, not a fallback trigger.

| `output` | Pydantic AI | Use for |
|---|---|---|
| `native` (default) | `NativeOutput` | Providers with JSON Schema structured output (Anthropic) |
| `tool` | `ToolOutput` | Providers with reliable forced tool calls |
| `prompted` | `PromptedOutput` | Any model: the schema goes in the prompt (cheap OpenAI-compatible providers) |

## Base URLs and keys

`models.py` builds every client with `base_url` and `api_key` taken from config and the key lookup: `AnthropicProvider(api_key=..., base_url=...)`, `OpenRouterProvider(api_key=..., base_url=...)` or `OpenAIProvider(base_url=..., api_key=...)`. Nothing is read from `ANTHROPIC_BASE_URL`, `OPENAI_BASE_URL` or key variables other than the one named in `api_key_env`, so a value left in the shell by another tool never redirects requests. (`OpenRouterProvider` does read `OPENROUTER_APP_URL` / `OPENROUTER_APP_TITLE`, if set, for OpenRouter's app attribution headers; they change no URL or key.) Keys are `SecretStr`, never copied into `os.environ`, logged or written to the ledger.

## Adding a provider

- **OpenRouter:** `kind = "openrouter"` (OpenAI-compatible on the wire, built as Pydantic AI's `OpenRouterModel` so the charge OpenRouter reports reaches the ledger). Routing preferences such as `provider = { data_collection = "deny" }` go in the model's `extra_body`.
- **OpenAI-compatible** (most providers, local servers): add `[providers.name]` with `kind = "openai"`, `base_url`, `api_key_env` (and `headers` if needed), then `[models.alias]` entries and route them. Config only, no code.
- **New wire protocol:** add a value to `ProviderKind` in `config.py` and a branch in the model factory (`build_model` and `model_settings` in `models.py`) that builds the matching Pydantic AI model with an explicit base URL.

## Cost accounting

`cost = (uncached_input × input + cache_read × cache_read_price + output × output) / 1e6` (`Price.cost`), applied to each response of the call on its own (a call makes more than one request when invalid output is retried, and with fallbacks the responses can come from different models): a response that carries a provider-reported charge in `provider_details["cost"]` costs that charge; any other response is priced from its own token usage and the config price of the model that produced it (found from the model name it reports; `cache_read_price` falls back to the input price). The call's cost is the sum. The ledger's `model`, `model_id` and `provider` name the model that gave the final answer, and its token counts are the call's totals.

OpenRouter (FR-L6): `kind = "openrouter"` builds Pydantic AI's `OpenRouterModel`, which copies OpenRouter's `usage.cost` into `provider_details["cost"]` (and `usage.is_byok` / `cost_details.upstream_inference_cost` into `is_byok` / `upstream_inference_cost`). Requests ask for usage accounting (`usage = {"include": true}`). With a BYOK key OpenRouter's `cost` is only its fee, so the gateway adds the upstream charge, as Pydantic AI does for its own `usage.cost`. Pydantic AI only copies a non-zero `cost`, so a free call reported as `0` is priced from config. A test replays a mocked OpenRouter HTTP response with `usage.cost` and checks the ledger records it.

Every successful call appends one JSON line to the ledger with `task`, `model` (alias), `model_id`, `provider`, `input_tokens`, `output_tokens`, `cache_read_tokens`, `cost_usd`, `seconds` and `at`, and with `reference` when the caller passed one. A reference is `kind:id` (such as `lead:3`), checked before the call, not sent to the model, and never personal data; lines without one, such as all older ones, stay valid. Prompt text and keys are never stored or logged. Failed calls are not recorded. If the line cannot be written (an `OSError` such as a full disk, a read-only folder or a directory at the ledger path), the call's validated output is still returned, since the provider has already billed it, and an ERROR names the ledger path, the error, the task and the call's cost and warns that the spending caps and `usage` totals will undercount that call.

`ledger.read()` parses the file line by line and skips blank lines. A last line with no trailing newline that does not parse is an append cut short (a crash mid-write): it is skipped with a WARNING naming the file and line number, and the next `append()` cuts it off the file (another WARNING) before writing, so it never becomes a damaged middle line; an unterminated last line that is a valid record is kept and only gets its newline. The file is read as bytes and each line decoded as UTF-8. Any other line that does not parse, or is not UTF-8 text, raises `LedgerError` (a subclass of `LLMError`, exported by the package) with one line, `Ledger <path> line N is not a valid record: <reason>`, so a damaged ledger never makes the spending caps silently undercount. `check_budget` lets it propagate, so a capped call fails before any model is called; `outreel-llm usage` prints it and exits with 1; the studio and agent commands report it like any other `LLMError`. Fix or delete the line named in the message to continue.

## Spending caps

`[limits]` in `config/llm.toml` is optional (FR-L8):

```toml
[limits]
daily_usd = 5.0        # all tasks together, per UTC day

[limits.tasks]
video_script = 2.0     # one task, per UTC day
```

Before each call `LLM.check_budget(task)` reads the ledger, keeps the rows whose `at` falls on today's UTC date, and sums `cost_usd`: over all rows for `daily_usd`, over the task's rows for its `[limits.tasks]` entry (the task name as passed to `generate`). A `[limits.tasks]` name must also have a `[routes]` entry, so a misspelled cap is a config error instead of a cap that never applies. If a sum has reached its cap, `BudgetExceeded` is raised before any model is built or called, and nothing is written to the ledger. Its one-line message gives the spending, the cap and the config key to raise.

The check runs before the call, not during it, so the call that crosses a cap still completes and the next one is refused; a day can end slightly over the cap by at most one call. Caps rely on the ledger, so a config with `[limits]` and no `[ledger] path` is rejected. Without `[limits]` the ledger is not read before calls. `outreel-llm usage --today` prints today's totals and each cap with the amount left (or `reached`).

## Testing

- `LLM.load(path, model_override=TestModel())` (or a `FunctionModel`) serves every task without keys or network; calls are still written to the ledger with provider `test`.
- Fallback, key skipping and cost tests replace `build_model` with a factory that returns one `FunctionModel` per alias, so each model can succeed, fail or return bad output on cue.
- Tests clear the provider key variables and use temporary config files; CI has no secrets.

## Defaults (December 2026)

| Task | Route |
|---|---|
| `video_script`, `product_brief`, `outreach_message` | DeepSeek V4.1 Flash (OpenRouter) → DeepSeek direct → Claude Opus 5.5 |
| `lead_score`, `reply_triage` | DeepSeek V4.1 Flash (OpenRouter) → DeepSeek direct → Claude Haiku 5.5 |
| `default` | DeepSeek V4.1 Flash (OpenRouter) → DeepSeek direct → Claude Sonnet 5.5 |

Why: [ADR-0003](../adr/0003-default-model-routes.md).
