# Software Architecture Document (SAD)

| | |
|---|---|
| System | Outreel |
| Version | 0.1 (studio and LLM gateway implemented; agent designed) |
| Updated | December 2026 |

## 1. Purpose and scope

This document describes the architecture of Outreel: its context, building blocks, runtime behaviour, deployment, cross-cutting concerns and the reasons behind them. Requirements are in [requirements.md](../01-product/requirements.md); individual decisions are in [ADRs](../adr/README.md).

## 2. Architectural drivers

| Driver | Source | Architectural response |
|---|---|---|
| LLM cost per lead ≤ $0.01 | NFR-1 | LLM only for judgement and writing; everything else is code; short pre-trimmed prompts; cheap default model; prompt-cache-friendly ordering |
| Switch providers without code changes | NFR-5, FR-L2 | Gateway with config-driven routes ([ADR-0002](../adr/0002-provider-agnostic-llm-gateway.md)) |
| Keep working when a provider fails | NFR-4 | Ordered fallback chain per task |
| Runs on any laptop | NFR-3 | Bundled ffmpeg, free TTS, CPU rendering ([ADR-0004](../adr/0004-local-rendering-bundled-ffmpeg.md)) |
| Nothing misleading or spammy leaves the system | NFR-7 | Human review gates; no social DM automation ([ADR-0006](../adr/0006-human-in-the-loop-and-compliance.md)) |
| One person maintains it | constraint | Python only, monorepo, few dependencies ([ADR-0001](../adr/0001-monorepo-uv-workspace.md)) |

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
| Public web (planned) | HTTP GET | Public HTML | Skip lead, log reason |
| Email provider (planned) | Approved messages | Delivery status, replies | Retry with back-off; stop on bounces |

## 4. Building blocks (container view)

```mermaid
flowchart LR
    subgraph repo[outreel monorepo · uv workspace]
        direction LR
        cfg["config/llm.toml"]
        env[".env keys"]

        subgraph llm[packages/llm · outreel-llm]
            router[LLM router]
            prov[Provider adapters<br/>Anthropic · OpenAI-compatible]
            led[Ledger writer]
            lcli[CLI: check · usage]
        end

        subgraph studio[apps/studio · outreel-studio]
            sg[scriptgen]
            tts2[tts]
            vis[visuals]
            sub[subtitles]
            ren[render]
            scli[CLI: script · render · make]
        end

        subgraph agent[apps/agent · outreel-agent · planned]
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
    sc & msg & tri --> router
    demo --> sg & ren
```

| Block | Responsibility | Depends on |
|---|---|---|
| **outreel-llm** | Load config, route a task to a model chain, call providers, validate JSON, record usage | `anthropic`, `openai` SDKs, `python-dotenv` |
| **outreel-studio** | Brief → script → audio → clips → subtitles → MP4 | outreel-llm, `edge-tts`, Pillow, bundled ffmpeg |
| **outreel-agent** | Lead lifecycle from import to reply | outreel-llm, outreel-studio |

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
    CLI->>GW: json("video_script", system, brief, schema)
    loop models in route until one succeeds
        GW->>P: request (JSON schema / JSON mode)
        P-->>GW: reply + usage
    end
    GW-->>CLI: validated script
    CLI-->>Op: script.json (review & edit)
    Op->>CLI: render product.json script.json
    loop each scene
        CLI->>TTS: scene text
        TTS-->>CLI: audio + word timings
    end
    CLI->>FF: photo → zoom clip (per scene)
    CLI->>CLI: write ASS subtitles from word timings
    CLI->>FF: concat clips + voice + subtitles (+ music)
    FF-->>Op: video.mp4 + video.txt
```

### 5.2 One lead through the agent (planned)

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
    D->>M: demo video link
    M->>Op: draft in review queue
    Op->>TX: approve / edit / reject
    TX-->>T: replies
    T->>Op: buying signals escalated
```

Lead states: `new → enriched → qualified → demoed → drafted → approved → sent → replied → won | lost | unsubscribed`, with `rejected` and `skipped` as exits.

### 5.3 Provider failure

A `ProviderError` (network, HTTP error, rate limit, refusal, output cut off) moves the router to the next model in the route. A model whose key is missing is skipped without a call. If no model has a key the caller gets `NoProviderAvailable` naming the missing variables; if all fail it gets a `ProviderError` listing each failure. Invalid JSON is re-asked once with the parse error appended.

## 6. Deployment view

| Stage | Where it runs | Notes |
|---|---|---|
| v0.x (now) | Operator's laptop (macOS tested) | `uv sync`; keys in `.env`; outputs next to the brief; ledger in `data/` |
| Daily agent runs (planned) | Same laptop via a scheduler, or a small VPS | Needs fonts for libass on Linux; email credentials; lead store on disk (SQLite planned) |
| Web UI (later) | Single small server | Same packages behind a thin web layer |

No server component exists today; nothing is exposed to the internet.

## 7. Cross-cutting concepts

| Concern | Approach |
|---|---|
| **Configuration** | `config/llm.toml` (non-secret, committed) + `.env` (secret, ignored). Config is found by walking up from the working directory or via `OUTREEL_LLM_CONFIG`. |
| **Secrets** | Only environment variables named in config. The Anthropic base URL is set explicitly so a stray `ANTHROPIC_BASE_URL` in the shell is not used by accident. |
| **Cost control** | Ledger per call; provider-reported cost preferred; prices in config for estimates; cheap default routes; stable prompt prefixes for caching. |
| **Structured output** | JSON Schema where the provider supports it; JSON mode plus schema in the prompt otherwise; parse, shape-check, re-ask once ([ADR-0005](../adr/0005-json-output-strategy.md)). |
| **Error handling** | Provider errors are recoverable (fallback); input errors (missing images, bad script) stop with a clear message before any expensive work. |
| **Privacy** | Only public lead data is processed; OpenRouter routed to providers that do not train on prompts; nothing leaves except to configured providers. |
| **Compliance** | Human gates for scripts and outgoing messages; no social DM automation; unsubscribe honoured; no re-uploads. |
| **Testing** | Router logic tested with fake providers (no network, no keys). Rendering checked by producing the demo video. |

## 8. Quality scenarios

| Scenario | Expected response |
|---|---|
| OpenRouter returns 503 during a script request | The next model in `video_script` handles it; the ledger shows which model answered |
| The operator wants every task on Claude | Edit routes or remove the other keys; no code change |
| A month of daily runs on 1,000 leads | Ledger shows cost by task; default routes keep it within NFR-1 |
| A model returns prose around the JSON | The JSON is extracted; if still invalid, one corrective retry, then a clear error |
| A new team member runs the demo | `uv sync` + two commands; no GPU or system packages |

## 9. Risks and technical debt

| Risk / debt | Impact | Mitigation |
|---|---|---|
| Edge TTS is an unofficial free endpoint | Voiceover could stop working | Add a TTS provider interface with paid fallbacks (ElevenLabs, Azure, OpenAI) |
| Subtitle font path is macOS-specific | Wrong font on Linux/Windows | Bundle an open font or make the font dir configurable |
| Provider price tables in config go stale | Wrong cost estimates | Prefer provider-reported cost; review prices monthly |
| Light JSON shape check (top level only) | Bad nested data could pass | Validate nested fields in the caller (`Script.validate`); consider full JSON Schema validation |
| Platforms ship free generators | Studio alone has little value | Service positioning, hook variants, outreach demos ([ADR-0007](../adr/0007-service-first-positioning.md)) |
| Deliverability of cold email | Domain lands in spam | Low daily volume, warmed domain, unsubscribe, personal content |

## 10. Glossary

| Term | Meaning |
|---|---|
| Brief | `product.json` describing one product |
| Route | Ordered list of models for one task in `config/llm.toml` |
| Ledger | `data/llm_usage.jsonl`, one line per LLM call |
| Hook | The first line of a video, meant to stop the scroll |
| Operator | The person running Outreel |
| Lead | A prospective client of the operator |
