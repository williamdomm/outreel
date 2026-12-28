# Software Architecture Document (SAD)

| | |
|---|---|
| System | Outreel |
| Version | 0.6.0 (studio, LLM gateway and agent implemented; the operator sends messages by hand) |
| Updated | December 2026 |

## 1. Purpose and scope

This document describes the architecture of Outreel: its context, building blocks, runtime behaviour, deployment, cross-cutting concerns and the reasons behind them. Requirements are in [requirements.md](../01-product/requirements.md); individual decisions are in [ADRs](../adr/README.md).

## 2. Architectural drivers

| Driver | Source | Architectural response |
|---|---|---|
| LLM cost per lead ≤ $0.01 | NFR-1 | LLM only for judgement and writing; everything else is code; short pre-trimmed prompts; cheap default model; prompt-cache-friendly ordering |
| Switch providers without code changes | NFR-5, FR-L2 | Gateway with config-driven routes ([ADR-0002](../adr/0002-provider-agnostic-llm-gateway.md)) on Pydantic AI ([ADR-0008](../adr/0008-pydantic-ai-gateway.md)) |
| Keep working when a provider fails | NFR-4 | Ordered fallback chain per task (Pydantic AI `FallbackModel`) |
| Runs on any laptop | NFR-3 | Bundled ffmpeg, free TTS, CPU rendering ([ADR-0004](../adr/0004-local-rendering-bundled-ffmpeg.md)) |
| Nothing misleading or spammy leaves the system | NFR-7 | Human review gates; no social DM automation ([ADR-0006](../adr/0006-human-in-the-loop-and-compliance.md)) |
| One person maintains it | constraint | Python only, monorepo, well-known libraries over hand-written code ([ADR-0001](../adr/0001-monorepo-uv-workspace.md), [ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md)) |
| Changes must not break what works | NFR-10…19 | Ruff, mypy strict, hermetic pytest suite with a coverage gate, CI on every push ([ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md)) |

## 3. System context

```mermaid
flowchart TB
    op([Operator<br/>freelancer / agency])
    client([Client / lead<br/>online seller])

    subgraph outreel[Outreel · runs on operator's machine]
        sys[Outreel]
    end

    llm[(LLM providers<br/>OpenRouter · Anthropic · DeepSeek)]
    tts[(Edge TTS service)]
    web[(Public web<br/>lead websites, product pages)]
    mail[(Email provider<br/>SMTP / API)]

    op -- briefs, photos, lead lists,<br/>approvals --> sys
    sys -- videos, drafts, reports --> op
    sys -- prompts --> llm
    sys -- script text --> tts
    sys -- fetch public pages --> web
    sys -- approved emails --> mail --> client
    client -- replies --> mail --> sys
    op -. manual DMs .-> client
```

External dependencies and what crosses each boundary:

| External system | Data sent | Data received | Failure handling |
|---|---|---|---|
| LLM providers | Instructions + trimmed brief / lead summary | JSON or text, token usage, cost | Fallback to next model in route |
| Edge TTS | Scene text | MP3 audio + word boundaries | Task fails with a clear error (no fallback yet) |
| Public web | HTTP GET | Public HTML, product photos | `brief` fails with one line; `enrich` skips the lead with the reason, or leaves it `new` when the site is unreachable |
| Email provider (planned) | Approved messages | Delivery status, replies | Retry with back-off; stop on bounces |

## 4. Building blocks (container view)

```mermaid
flowchart LR
    subgraph repo[outreel monorepo · uv workspace]
        direction LR
        cfg["config/llm.toml"]
        env[".env keys"]

        subgraph llm[packages/llm · outreel-llm]
            router[LLM gateway<br/>routes + FallbackModel]
            prov[Pydantic AI models<br/>Anthropic · OpenAI-compatible]
            led[Ledger writer]
            lcli[CLI: check · usage]
        end

        subgraph studio[apps/studio · outreel-studio]
            mod[models<br/>Product · Script]
            sg[scriptgen]
            tts2[tts]
            vis[visuals]
            sub[subtitles]
            ren[render]
            scli[CLI: script · render · make]
        end

        subgraph agent[apps/agent · outreel-agent · implemented; sending by hand]
            src[sources]
            enr[enrich + filter]
            sc[score]
            demo[demo]
            msg[draft]
            q[review queue]
            send[sender]
            tri[triage]
            store[(lead store)]
        end

        data[("data/llm_usage.jsonl")]
    end

    cfg --> router
    env --> prov
    router --> prov
    router --> led --> data
    sg --> router
    scli --> mod & sg & ren
    sc & msg & tri --> router
    demo --> sg & ren
```

| Block | Responsibility | Modules | Depends on |
|---|---|---|---|
| **outreel-llm** | Load config, route a task to a model chain, call providers, validate structured output, record usage | `config` · `settings` · `models` · `gateway` · `ledger` · `log` · `cli` ([details](llm-gateway.md)) | Pydantic AI (`pydantic-ai-slim[anthropic,openai]`), Pydantic, pydantic-settings, python-dotenv, Rich, Typer |
| **outreel-studio** | Brief → script → audio → clips → subtitles → MP4 | `models` · `settings` · `webpage` · `robots` · `briefgen` · `scriptgen` · `tts` · `voicecache` · `voices` · `images` · `footage` · `visuals` · `layout` · `logo` · `disclosure` · `music` · `loudness` · `subtitles` · `ffmpeg` · `render` · `preview` · `batch` · `platforms` · `plan` · `cli` ([details](studio-pipeline.md)) | outreel-llm, Pydantic, pydantic-settings, `edge-tts`, platformdirs, Pillow, `imageio-ffmpeg`, httpx2, Beautiful Soup, Typer |
| **outreel-agent** | Lead lifecycle from import to reply. Implemented: CSV import into a SQLite lead store with append-only state history, website enrichment, lead rules, scoring (`lead_score`), sample videos rendered with the studio, intro drafts (`outreach_message`, Jinja2 template), the review queue, `.eml` files of approved messages, recorded outcomes and triage of pasted replies (`reply_triage`); sending from outreel is planned | `leads` · `store` · `importer` · `enrich` · `qualify` · `score` · `demo` · `drafts` · `outbox` · `triage` · `todo` · `stats` · `exporter` · `backup` · `costs` · `evals` · `settings` · `cli` ([design](agent-pipeline.md)) | outreel-llm, outreel-studio, SQLAlchemy 2 (SQLite), Pydantic, pydantic-settings, email-validator, httpx2, Jinja2, Click (`click.edit`), Rich, Typer |

Dependency rule: `agent → studio → llm`. Lower layers never import higher ones. Only `outreel-llm` talks to LLM providers.

## 5. Runtime views

### 5.1 Render a video (implemented)

```mermaid
sequenceDiagram
    actor Op as Operator
    participant CLI as outreel-studio
    participant GW as outreel-llm
    participant P as LLM provider(s)
    participant TTS as Edge TTS
    participant FF as ffmpeg

    Op->>CLI: script product.json
    CLI->>GW: generate("video_script", instructions, brief, ScriptDraft)
    loop models in route until one succeeds
        GW->>P: request (native / tool / prompted output)
        P-->>GW: reply + usage
    end
    GW-->>CLI: validated script
    CLI-->>Op: script.json (review & edit)
    Op->>CLI: render product.json script.json
    loop each scene
        CLI->>TTS: scene text
        TTS-->>CLI: audio + word timings
    end
    CLI->>FF: photo → zoom clip, or footage → fitted clip (per scene)
    CLI->>CLI: write ASS subtitles from word timings
    CLI->>FF: concat clips + voice + subtitles (+ music)
    FF-->>Op: video.mp4 + video.txt
```

### 5.2 One lead through the agent (sending is by hand today)

```mermaid
sequenceDiagram
    participant S as Sources
    participant E as Enrich/filter
    participant SC as Score
    participant D as Demo (studio)
    participant M as Draft
    actor Op as Operator
    participant TX as Sender
    participant T as Triage

    S->>E: lead row
    E->>E: fetch public site, extract products & contact, apply rules
    E->>SC: trimmed summary
    SC->>D: product to demo
    D->>Op: brief + script for review
    Op->>D: reviewed script, render
    D->>M: demo video
    M->>Op: draft in review queue
    Op->>TX: approve / edit / reject
    TX-->>T: replies (pasted by the operator)
    T->>Op: buying signals escalated
```

Lead states: `new → enriched → qualified → demoed → drafted → approved → sent → replied → won | lost | unsubscribed`, with `rejected` and `skipped` as exits. `outreel-agent draft` may also move a lead picked by hand straight from `new` to `drafted`. The operator can reopen a `skipped` lead (`leads reopen`). An `approved` lead whose address or domain is suppressed before sending moves to `unsubscribed`.

### 5.3 Provider failure

A model API error (network, HTTP error, rate limit, no answer within the `[timeouts]` limit), a refusal or cut-off output moves Pydantic AI's `FallbackModel` to the next model in the route. A model whose key is missing is skipped without a call. If no model has a key the caller gets `NoProviderAvailable` naming the missing variables; if all fail it gets an `LLMError` listing each failure. Output that fails Pydantic validation is re-asked once with the validation errors.

## 6. Deployment view

| Stage | Where it runs | Notes |
|---|---|---|
| v0.x (now) | Operator's laptop (macOS tested) | `uv sync`; keys in `.env`; outputs next to the brief; ledger in `data/` |
| Daily agent runs (planned) | Same laptop via a scheduler, or a small VPS | Needs fonts for libass on Linux; email credentials; lead store on disk (SQLite, `data/agent.db`, [ADR-0010](../adr/0010-sqlite-sqlalchemy-lead-store.md)) |
| Web interface | The same laptop, `outreel-web` | A thin layer over the same packages and files, reachable from that computer only ([ADR-0011](../adr/0011-local-web-interface.md)) |

The web interface is the only server component. It listens on 127.0.0.1, so nothing is exposed to the internet.

## 7. Technology

| Area | Choice | Why |
|---|---|---|
| Language and packaging | Python 3.11 / 3.12, uv workspace with one lockfile | [ADR-0001](../adr/0001-monorepo-uv-workspace.md) |
| LLM access | Pydantic AI: Anthropic model (official SDK), OpenAI chat model for OpenAI-compatible APIs, `FallbackModel`, `NativeOutput` / `ToolOutput` / `PromptedOutput` | [ADR-0008](../adr/0008-pydantic-ai-gateway.md) |
| Data, config and settings | Pydantic v2 models, pydantic-settings | [ADR-0008](../adr/0008-pydantic-ai-gateway.md), [ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md) |
| Command lines | Typer | [ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md) |
| Logging | stdlib `logging` + Rich `RichHandler`, or JSON lines | [ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md) |
| Media | Pillow, ffmpeg from `imageio-ffmpeg`, libass, Edge TTS | [ADR-0004](../adr/0004-local-rendering-bundled-ffmpeg.md) |
| Web pages (`brief`) | httpx2 (the HTTP client Pydantic AI and the OpenAI SDK already use; MockTransport in tests), Beautiful Soup 4 with the standard-library `html.parser` | [ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md) (well-known, typed libraries) |
| Quality | Ruff, mypy strict (Pydantic plugin), pytest + pytest-cov, pre-commit, GitHub Actions, Dependabot | [ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md) |

## 8. Cross-cutting concepts

| Concern | Approach |
|---|---|
| **Configuration** | `config/llm.toml` (non-secret, committed), validated by Pydantic models that reject unknown keys. Found by walking up from the working directory or via `OUTREEL_LLM_CONFIG`. |
| **Settings and secrets** | `Settings` (pydantic-settings, `OUTREEL_` prefix, `.env`) holds the config path, log level and log format; the studio's `StudioSettings` holds the fonts folder, subtitle font and voiceover cache folder (`OUTREEL_FONTS_DIR`, `OUTREEL_SUBTITLE_FONT`, `OUTREEL_CACHE_DIR`); the agent's `AgentSettings` holds the lead store path, the allowed niches, the sender of intro messages and the daily send cap (`OUTREEL_AGENT_DB`, `OUTREEL_ALLOWED_NICHES`, `OUTREEL_SENDER_NAME`, `OUTREEL_SENDER_ADDRESS`, `OUTREEL_SENDER_EMAIL`, `OUTREEL_DAILY_SEND_CAP`). Provider keys are looked up by the variable each provider names in `api_key_env`: process environment first, then the repository-root and working-directory `.env`; held as `SecretStr`, never copied into `os.environ`, logged or written to the ledger. Every provider's base URL is passed from config, so `ANTHROPIC_BASE_URL` / `OPENAI_BASE_URL` in the shell are never used. |
| **Logging** | Libraries log through `logging.getLogger(__name__)`; only the command lines call `configure_logging()`, which installs a Rich handler on stderr, or with `OUTREEL_LOG_FORMAT=json` one that writes JSON lines without keys or lead contact data ([rules](../03-design/cli.md)). Level: `--log-level/-v` on `outreel-studio`, `outreel-agent` and `outreel-llm`, else `OUTREEL_LOG_LEVEL`, default `INFO`; level names in any letter case (`LogLevel`), an unknown one is a one-line error. Results go to stdout. Each LLM call logs one INFO line (task, model, tokens, cost, seconds); prompt text is not logged. |
| **Cost control** | Ledger per call; provider-reported cost used when the response carries it; prices in config otherwise; cheap default routes; stable prompt prefixes for caching. |
| **Structured output** | A Pydantic model per call; per-model mode `native`, `tool` or `prompted`; Pydantic validates the whole object and Pydantic AI re-asks once on errors ([ADR-0008](../adr/0008-pydantic-ai-gateway.md)). Studio files (`product.json`, `script.json`) are Pydantic models too. |
| **Error handling** | Provider errors are recoverable (fallback). Gateway failures surface as `LLMError` / `NoProviderAvailable`. Input and config errors (missing images, invalid brief or script, missing or invalid `config/llm.toml` as `ConfigError`) stop the CLI with one message and exit status 1 before any expensive work. |
| **Privacy** | Only public lead data is processed; OpenRouter routed to providers that do not train on prompts; nothing leaves except to configured providers. |
| **Compliance** | Human gates for scripts and outgoing messages; no social DM automation; unsubscribe honoured; no re-uploads. |
| **Testing strategy** | Unit tests in `packages/llm/tests`, `apps/studio/tests` and `apps/agent/tests`, hermetic: no network, no keys, no real LLM call. The gateway is tested with Pydantic AI `TestModel` / `FunctionModel` (fallback, key skipping, retries, cost, ledger); studio script generation with a `FunctionModel` behind `LLM.load(model_override=...)`; command lines with Typer's `CliRunner`; the agent's lead store on a SQLite file in each test's temporary folder (including a check that the database refuses edits to the history); agent intro drafting with a `FunctionModel` behind `LLM.load(model_override=...)` and the `edit` command with a stubbed `click.edit`. `render.py` is covered by an end-to-end render (`test_render_e2e.py`, marker `render`) of two scenes with the real bundled ffmpeg and a stubbed TTS, probed for size, H.264, AAC and duration; the voiceover cache by `test_voicecache.py`, which counts calls to a stubbed Edge TTS across two runs (every test points `OUTREEL_CACHE_DIR` into its temporary folder); `tts.py` (Edge TTS, network) is excluded from coverage and checked by rendering the demo video. |
| **Quality gates and CI** | `uv lock --check`, `ruff check`, `ruff format --check`, `mypy` (strict), `pytest -n auto --cov` (pytest-xdist, at most 4 processes; fails below 80 %), locally (also as pre-commit hooks) and in GitHub Actions on Python 3.11 and 3.12 on Ubuntu on every push and pull request; the tests also run on Python 3.12 on macOS weekly and on demand (`macos.yml`). pip-audit checks the locked packages for known vulnerabilities on every push and pull request and weekly (`audit.yml`). Dependabot proposes uv and Actions updates weekly ([ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md)). |

## 9. Quality scenarios

| Scenario | Expected response |
|---|---|
| OpenRouter returns 503 during a script request | The next model in `video_script` handles it; the ledger shows which model answered |
| The operator wants every task on Claude | Edit routes or remove the other keys; no code change |
| A month of daily runs on 1,000 leads | Ledger shows cost by task, `outreel-agent stats` per lead; default routes keep it within NFR-1 |
| A model returns output that does not validate | One corrective retry with the validation errors, then a clear `LLMError` |
| A new team member runs the demo | `uv sync` + two commands; no GPU or system packages |

## 10. Risks and technical debt

| Risk / debt | Impact | Mitigation |
|---|---|---|
| Edge TTS is an unofficial free endpoint | Voiceover could stop working | Add a TTS provider interface with paid fallbacks (ElevenLabs, Azure, OpenAI) |
| Subtitle font (Arial Black) is not installed on most Linux systems | libass substitutes another font, so the look differs | Fonts folder per platform and configurable (`OUTREEL_FONTS_DIR`, `OUTREEL_SUBTITLE_FONT`); a warning is logged before rendering. Remaining: bundle an open-licensed font |
| Provider price tables in config go stale | Wrong cost estimates | Prefer provider-reported cost; review prices monthly |
| Platforms ship free generators | Studio alone has little value | Service positioning, hook variants, outreach demos ([ADR-0007](../adr/0007-service-first-positioning.md)) |
| Deliverability of cold email | Domain lands in spam | Low daily volume, warmed domain, unsubscribe, personal content |

## 11. Glossary

| Term | Meaning |
|---|---|
| Brief | `product.json` describing one product |
| Route | Ordered list of models for one task in `config/llm.toml` |
| Ledger | `data/llm_usage.jsonl`, one line per LLM call |
| Hook | The first line of a video, meant to stop the scroll |
| Operator | The person running Outreel |
| Lead | A prospective client of the operator |
