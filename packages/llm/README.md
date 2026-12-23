# outreel-llm

One interface over several LLM providers, built on [Pydantic AI](https://ai.pydantic.dev/). Callers name a **task**; `config/llm.toml` decides which models serve it, in which order, at what price. Design: [meta/02-architecture/llm-gateway.md](../../meta/02-architecture/llm-gateway.md), decisions: [ADR-0002](../../meta/adr/0002-provider-agnostic-llm-gateway.md), [ADR-0008](../../meta/adr/0008-pydantic-ai-gateway.md).

- Anthropic through Pydantic AI's Anthropic model (official `anthropic` SDK), and any OpenAI-compatible API (OpenRouter, DeepSeek, local servers) through its OpenAI chat model.
- Per-task routes with fallback: models without a key are skipped, failures and requests that take too long move to the next model (Pydantic AI `FallbackModel`).
- Structured output validated by Pydantic, with a corrective retry on invalid output.
- A JSON Lines cost ledger: tokens, USD and seconds per call.

## Public API

```python
from pydantic import BaseModel

from outreel_llm import LLM, LLMError, NoProviderAvailable


class Verdict(BaseModel):
    score: int
    reason: str


llm = LLM.load()  # finds config/llm.toml, reads keys from the environment or .env; no network
try:
    verdict = llm.generate(
        "lead_score",
        instructions="Score this lead from 0 to 10 and say why.",
        prompt=lead_summary,
        output_type=Verdict,  # the return value is a validated Verdict
    )
except NoProviderAvailable as e:  # no model on the route has a key; names the env vars to set
    ...
except LLMError as e:  # every model failed, or no valid output came back
    ...
```

| Name | What it is |
|---|---|
| `LLM.load(config_path=None, *, model_override=None)` | Builds the gateway from `config/llm.toml` (found by walking up from the working directory, or `OUTREEL_LLM_CONFIG`). Keys come from the environment, then the repository-root and working-directory `.env`, held as `SecretStr`. |
| `LLM.generate(task, *, instructions, prompt, output_type, output_retries=1, reference=None)` | Runs the task's route and returns an `output_type` instance. `reference` (`kind:id`, such as `lead:3`; an id, never personal data) is kept on the ledger line. Tasks without a route use `routes.default`. |
| `LLM.has_key(provider)` | Whether a provider's key is set. |
| `LLM.for_evaluation(on_call, *, model=None)` | A gateway like this one that hands each call's `UsageRecord` and output to `on_call` and, with `model`, uses only that alias. Its calls are real: billed, in the ledger, held to the caps. |
| `LLMError` | A `RuntimeError`: every model failed, or no valid output came back. |
| `NoProviderAvailable` | Subclass of `LLMError`: no model on the route has a key. |
| `BudgetExceeded` | Subclass of `LLMError`: a `[limits]` daily cap is reached, so no model was called. Carries `task`, `scope` (`"daily"` or `"task"`), `spent_usd` and `cap_usd`. |
| `LedgerError` | Subclass of `LLMError`: a ledger line is not a valid record (`Ledger <path> line N is not a valid record: <reason>`), so caps cannot be checked; no model was called. A last line cut short by a crash mid-append is skipped with a warning instead. |
| `ConfigError` | A `ValueError` from `LLM.load`: `config/llm.toml` is missing, not valid TOML (the message gives the line) or fails validation (errors summarised as `location: message`). The message is one line naming the file. |
| `UsageRecord` | One ledger row (task, model alias, model id, provider, tokens, cost, seconds, time, optional reference). |
| `configure_logging(level, log_format)` | Log handler on stderr at a `LogLevel` (or its name in any letter case), as Rich text or JSON lines (`LogFormat`), for command lines; the library itself only logs through `logging.getLogger(__name__)`. |

### Testing code that calls the gateway

Pass a Pydantic AI test model; it serves every task with no keys and no network, and calls are still written to the ledger with provider `test`:

```python
from pydantic_ai.models.test import TestModel

llm = LLM.load(config_path, model_override=TestModel())
```

Use `pydantic_ai.models.function.FunctionModel` when a test needs to control the reply.

## Configuration (`config/llm.toml`)

| Table | Keys |
|---|---|
| `[providers.<name>]` | `kind` (`"anthropic"`, `"openrouter"` or `"openai"`), `base_url`, `api_key_env`, optional `headers`. With `"openrouter"` the ledger records the charge OpenRouter reports instead of the config price |
| `[models.<alias>]` | `provider`, `id`, `price = { input, output, cache_read }` (USD per million tokens), `output` (`"native"` default, `"tool"`, `"prompted"`), `max_tokens` (default 8000), `effort` (Anthropic: `low` … `max`), `extra_body` |
| `[routes]` | task = ordered list of model aliases; `default` is required |
| `[ledger]` | `path` of the JSON Lines ledger, relative to the repository root |
| `[limits]` (optional) | `daily_usd`: cap on today's (UTC) total cost; `[limits.tasks]`: `task = USD` caps for single tasks (each task needs a `[routes]` entry). Checked against the ledger before each call; needs `[ledger] path` |
| `[timeouts]` (optional) | `request_seconds` (default 180): how long one request to one model may take, SDK retries included, before the next model is tried; `[timeouts.tasks]`: `task = seconds` for single routes (each task needs a `[routes]` entry) |

Unknown keys are errors. `base_url` is always passed to the client, so `ANTHROPIC_BASE_URL` or `OPENAI_BASE_URL` set in the shell never change where requests go.

Settings (environment or `.env`): `OUTREEL_LLM_CONFIG` (config path), `OUTREEL_LOG_LEVEL` (`DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` in any letter case; default `INFO`; any other value exits 1 with one line), `OUTREEL_LOG_FORMAT` (`rich`, the default, or `json`: [one JSON object per line](../../meta/03-design/cli.md)).

## Command line

```bash
uv run outreel-llm check                  # providers, whether their keys are set, each task's route, time limits
uv run outreel-llm usage --by task        # calls, tokens and USD from the ledger; also --by model / provider
uv run outreel-llm usage --today          # only today's (UTC) calls, plus spending against each [limits] cap
uv run outreel-llm usage --since 2026-12-01  # only calls on or after that UTC day (inclusive)
uv run outreel-llm usage --json           # the same totals as JSON (groups, total, caps with --today)
uv run outreel-llm ping [TASK]            # one tiny REAL request through TASK's route (default: "default")
uv run outreel-llm -v DEBUG check         # global -v/--log-level, placed before the command
uv run outreel-llm --version              # prints e.g. "outreel-llm 0.6.0" and exits
```

`check` and `usage` make no network calls. `ping` does: it sends one short prompt ("reply with pong") through the task's route, with the usual key skipping and fallbacks, and prints which model answered, the latency, the tokens and the cost. It is billed by the provider, written to the ledger and counted against the `[limits]` caps, like any other call. An unknown task uses the default route (with a note on stderr); no key, a reached cap or every model failing exits with status 1. In code: `reply, record = LLM.load().ping("video_script")`. Logs go to stderr at the level given by the global `-v/--log-level LEVEL` option (placed before the command; `DEBUG`, `INFO`, `WARNING`, `ERROR` or `CRITICAL` in any letter case, any other value is a usage error, exit 2), else `OUTREEL_LOG_LEVEL`, default `INFO`.

## Tests

```bash
uv run pytest packages/llm/tests
```

Tests use Pydantic AI `TestModel` / `FunctionModel` and temporary config files: no network, no keys.
