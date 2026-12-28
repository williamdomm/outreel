<div align="center">

# Outreel

**Turn product photos into scroll-stopping 9:16 videos, then let an agent bring them to the people who need them.**

AI product-video studio + outreach agent, built on a provider-agnostic LLM layer (Claude, OpenRouter, DeepSeek, any OpenAI-compatible API).

[![CI](https://github.com/williamdomm/outreel/actions/workflows/ci.yml/badge.svg)](https://github.com/williamdomm/outreel/actions/workflows/ci.yml)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-3776AB?logo=python&logoColor=white)
[![uv](https://img.shields.io/badge/managed%20with-uv-DE5FE9)](https://docs.astral.sh/uv/)
[![Ruff](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/astral-sh/ruff/main/assets/badge/v2.json)](https://github.com/astral-sh/ruff)
[![Checked with mypy](https://www.mypy-lang.org/static/mypy_badge.svg)](https://mypy-lang.org/)
[![Pydantic AI](https://img.shields.io/badge/LLM-Pydantic%20AI-E92063)](https://ai.pydantic.dev/)
![Status](https://img.shields.io/badge/status-early%20alpha-orange)
![GPU](https://img.shields.io/badge/GPU-not%20required-success)

</div>

<p align="center">
  <img src="docs/assets/demo-preview.png" alt="Four frames from the rendered demo video: scene headlines, a product photo and word-by-word subtitles" width="760">
  <br>
  <sub>Four frames from the bundled demo (<code>apps/studio/examples/demo</code>), rendered on a laptop with no API key: scene headline, product photo with gentle motion, and word-by-word subtitles in sync with the voiceover.</sub>
</p>

---

## What it does

| Part | Status | What you get |
|---|---|---|
| **Studio** (`apps/studio`) | Working | Product brief + photos (and optional video clips) → vertical video with a hook-first script, AI voiceover, word-by-word TikTok-style subtitles, scene headlines, caption and hashtags. ~30 s to render a 25 s video on a laptop. |
| **LLM gateway** (`packages/llm`) | Working | One call, many providers, with [Pydantic AI](https://ai.pydantic.dev/) underneath: `llm.generate(task, ..., output_type=MyModel)` returns a typed object validated by Pydantic (one corrective retry on invalid output), routes fall back through Pydantic AI's `FallbackModel`, and every call lands in a cost ledger (tokens, USD, seconds). |
| **Agent** (`apps/agent`) | Working from lead list to sorted reply; you send the messages | Today: `outreel-agent leads import <csv>` loads leads into a SQLite lead store (deduplicated by website domain, append-only state history), and `leads list` / `leads show` print them (`leads set-email` and `leads reopen` correct them by hand); `outreel-agent enrich` reads their public websites (`robots.txt` honoured) for products, photos and a business mailbox, and `outreel-agent qualify` keeps those that pass the lead rules; `outreel-agent score` rates them and picks the product to demo; `outreel-agent demo` prepares a sample video of the lead's own product, for that lead only, and renders it once you have reviewed the script; `outreel-agent draft <lead-id>` writes an intro (LLM sentences in a fixed template with a real sender and an unsubscribe placeholder) into a review queue that you work through with `review`, `approve`, `edit` and `reject`; `outreel-agent unsubscribe` puts an email address or domain on a suppression list that drafting, approval and import respect. `outreel-agent export` writes approved messages as `.eml` files that you send from your own mail client; outreel itself sends nothing, and you record what happened with `mark-sent`, `mark-replied`, `won` and `lost`, under a daily cap; `outreel-agent triage` sorts a pasted reply, honours opt-outs and suggests an answer; `outreel-agent todo` lists what waits for you, and `outreel-agent stats` shows the funnel, reply rate and LLM cost per lead; `outreel-agent backup` copies the lead store safely. Planned: finds leads and sends approved emails. |
| **Web interface** (`apps/web`) | Working | `outreel-web`: both of the above in the browser on your own computer, in Vietnamese and English |

Outreel is built for people who make product videos **for others** (freelancers, small agencies, in-house marketers) and want to produce them in volume without a GPU, a video editor, or a single-vendor AI bill.

## Quick start

Needs [uv](https://docs.astral.sh/uv/). ffmpeg is bundled through `imageio-ffmpeg`; nothing else to install.

```bash
git clone https://github.com/williamdomm/outreel.git
cd outreel
uv sync

# Render the demo video (no API key needed: the demo ships with a hand-written script)
uv run python apps/studio/examples/demo/make_images.py
uv run outreel-studio render apps/studio/examples/demo/product.json apps/studio/examples/demo/script.json
open apps/studio/examples/demo/video.mp4   # macOS; xdg-open on Linux, start on Windows
```

Prefer a browser? Everything is also in a web interface, in Vietnamese and English:

```bash
uv run outreel-web            # opens http://localhost:8321; only this computer can reach it
```

It makes videos from a product link or photos (scene editor, preview, render, download) and takes leads from a CSV file to a reply, one step at a time. It uses the same files as the commands below.

<p align="center">
  <img src="docs/assets/web-interface.jpg" alt="A video in the web interface: its photos, the scene editor and the finished video with its caption" width="760">
</p>

To let an LLM write the script, add a key for at least one provider:

```bash
cp .env.example .env          # OPENROUTER_API_KEY, ANTHROPIC_API_KEY or DEEPSEEK_API_KEY
uv run outreel-llm check      # which providers are ready, which model serves each task
uv run outreel-llm ping       # one tiny real (billed) request: which model answered, latency, tokens, cost
uv run outreel-studio brief https://shop.example/product -o products/bottle   # drafts product.json + photos from a public page
uv run outreel-studio script apps/studio/examples/demo/product.json   # writes script.json for you to review
uv run outreel-studio script apps/studio/examples/demo/product.json --variants 3   # or script.v1..v3.json, three different hooks
uv run outreel-studio preview apps/studio/examples/demo/product.json apps/studio/examples/demo/script.json   # one picture of every scene, no render
uv run outreel-studio batch products --jobs 2   # renders every script under products/ that changed since its video
```

## Architecture

```mermaid
flowchart LR
    subgraph inputs[Inputs]
        brief[product.json<br/>+ photos, clips]
        leads[lead list<br/>CSV / exports]
    end

    subgraph agent[apps/agent · outreel sends nothing; the operator does]
        enrich[enrich & filter<br/><i>code only</i>]
        score[score lead]
        draft[draft intro]
        review{{human review}}
        triage[sort replies]
    end

    subgraph studio[apps/studio]
        script[write script]
        edit{{human review<br/>script.json}}
        tts[voiceover<br/>Edge TTS]
        visuals[photo or footage → scene clip<br/>Pillow + ffmpeg]
        subs[word-by-word subtitles<br/>ASS / libass]
        render[final render<br/>1080×1920 H.264]
    end

    subgraph gw[packages/llm · Pydantic AI]
        router[LLM.generate<br/>task route → FallbackModel<br/>Pydantic-validated output]
        ledger[(cost ledger<br/>JSONL)]
        p2[Anthropic<br/>official SDK]
        p1[OpenRouter]
        p3[DeepSeek / any<br/>OpenAI-compatible]
    end

    brief --> script --> edit --> tts & visuals
    tts --> subs --> render
    visuals --> render
    leads --> enrich --> score --> script
    render --> draft --> review --> out[email / manual DM]
    out -.replies.-> triage

    script & score & draft & triage -.LLM call.-> router
    router --> p1 & p2 & p3
    router --> ledger

    config[config/llm.toml] -.routes & keys.-> router
```

**Design principles**

- **Code first, LLM second.** Scraping, filtering and rendering are plain code; the LLM only reads short, pre-trimmed text. This keeps the cost per lead around a cent.
- **Swap providers in config, never in code.** `config/llm.toml` maps each task to an ordered list of models. The first one with a key runs; failures fall through to the next.
- **A human approves what leaves the building.** Scripts are reviewed before rendering; outreach messages are approved before sending. No bot DMs on social platforms.
- **Runs on a laptop.** No GPU, no system ffmpeg, free voiceover.

The full Software Architecture Document, requirements and design decisions live in [`meta/`](meta/README.md).

## Repository layout

```
outreel/
├── config/llm.toml              providers, models, prices, task routes
├── packages/llm/                outreel-llm: provider-agnostic LLM gateway on Pydantic AI
│   ├── src/outreel_llm/         config · settings · models · gateway · ledger · log · cli
│   └── tests/                   TestModel / FunctionModel tests, no network or keys
├── apps/studio/                 outreel-studio: brief + photos → 9:16 video
│   ├── src/outreel_studio/      models · webpage · robots · briefgen · scriptgen · tts · visuals · logo · disclosure · music · loudness · subtitles · ffmpeg · render · preview · batch · plan · voices · cli
│   ├── tests/                   models, subtitles, frames, script generation, CLI
│   └── examples/demo/           sample brief, script and image generator
├── apps/agent/                  outreel-agent: outreach pipeline (from CSV import to sorted reply; sending is by hand)
│   ├── src/outreel_agent/       leads · store · importer · enrich · qualify · score · demo · drafts · outbox · triage · todo · stats · exporter · backup · costs · evals · settings · cli
│   └── tests/                   tmp SQLite store, CSV import, CLI
├── apps/web/                    outreel-web: the web interface over both, on your own computer
│   ├── src/outreel_web/         app · routes · projects · outreach · jobs · i18n · templates · static · locales
│   └── tests/                   every flow through the HTTP client, without network or keys
├── meta/                        product, requirements, architecture (SAD), design, ADRs
├── .github/                     CI workflow, Dependabot, issue and PR templates, CODEOWNERS
├── pyproject.toml               workspace, Ruff, mypy, pytest and coverage settings
├── Makefile                     developer shortcuts over uv (make help)
└── .pre-commit-config.yaml      the same checks as git hooks
```

## Configuring LLM providers

```toml
# config/llm.toml (excerpt)
[providers.openrouter]
kind = "openrouter"                    # OpenRouter; the ledger records the charge it reports
base_url = "https://openrouter.ai/api/v1"
api_key_env = "OPENROUTER_API_KEY"

[models.deepseek-flash]
provider = "openrouter"
id = "deepseek/deepseek-v4.1-flash"
output = "prompted"                  # native | tool | prompted
price = { input = 0.30, output = 1.20, cache_read = 0.006 }   # USD per 1M tokens

[routes]
video_script = ["deepseek-flash", "deepseek-direct", "claude-opus"]   # first with a key wins
```

- Add a provider: a `[providers.x]` block with `kind = "anthropic"`, `"openrouter"` or `"openai"` (any OpenAI-compatible API, no code). `base_url` is always sent from config, so `ANTHROPIC_BASE_URL` / `OPENAI_BASE_URL` in your shell never redirect requests.
- `output` picks how a model is asked for structured output: `native` (JSON Schema, the default), `tool` (a forced tool call) or `prompted` (schema in the prompt; works with any model).
- Run everything on Claude: put a Claude model first in each route, or leave the other keys empty.
- See where the money goes:

```bash
uv run outreel-llm usage --by task
uv run outreel-llm usage --by model
```

## Studio in detail

| Step | Tool | Notes |
|---|---|---|
| Script | LLM (`video_script` route) | Hook first, benefits only from the brief, clear CTA; structured output validated by Pydantic; you edit `script.json` before rendering |
| Voiceover | Edge TTS | Free, no key; per-word timings drive the subtitles |
| Visuals | Pillow + ffmpeg `zoompan` | Product kept whole on a blurred backdrop; alternating slow zoom in/out |
| Subtitles | ASS rendered by libass | 3 words per line, current word highlighted, pop-in animation |
| Output | H.264 + AAC, 30 fps: 1080×1920 (9:16, default), 1080×1080 (1:1) or 1920×1080 (16:9) with `--aspect` or `--platform` | Plus `video.srt` subtitles, a `video.cover.jpg` thumbnail and `video.txt` with caption and hashtags |

More in [apps/studio/README.md](apps/studio/README.md).

## Tech stack

| Area | Choice |
|---|---|
| Packaging and workspace | [uv](https://docs.astral.sh/uv/) workspace, one lockfile ([ADR-0001](meta/adr/0001-monorepo-uv-workspace.md)) |
| Language | Python 3.11 and 3.12 (both tested in CI) |
| Data and config models | [Pydantic v2](https://docs.pydantic.dev/), [pydantic-settings](https://docs.pydantic.dev/latest/concepts/pydantic_settings/) for `OUTREEL_*` settings and `.env` |
| LLM access | [Pydantic AI](https://ai.pydantic.dev/) (`pydantic-ai-slim[anthropic,openai]`): Anthropic via the official SDK, any OpenAI-compatible API, `FallbackModel`, typed structured output ([ADR-0008](meta/adr/0008-pydantic-ai-gateway.md)) |
| Command lines | [Typer](https://typer.tiangolo.com/) |
| Web interface | [FastAPI](https://fastapi.tiangolo.com/), [Jinja2](https://jinja.palletsprojects.com/) templates, [uvicorn](https://uvicorn.dev/); no Node ([ADR-0011](meta/adr/0011-local-web-interface.md)) |
| Logging | stdlib `logging` with [Rich](https://rich.readthedocs.io/)'s `RichHandler` on stderr, or JSON lines (`OUTREEL_LOG_FORMAT=json`) |
| Lead store | SQLite through the [SQLAlchemy 2](https://www.sqlalchemy.org/) ORM, append-only state history ([ADR-0010](meta/adr/0010-sqlite-sqlalchemy-lead-store.md)) |
| Images and video | [Pillow](https://python-pillow.org/), ffmpeg bundled by [imageio-ffmpeg](https://github.com/imageio/imageio-ffmpeg), subtitles rendered by libass |
| Voiceover | [edge-tts](https://github.com/rany2/edge-tts) |
| Lint and format | [Ruff](https://docs.astral.sh/ruff/) (Google docstring convention, line length 100) |
| Types | [mypy](https://mypy-lang.org/) strict with the Pydantic plugin |
| Tests | [pytest](https://docs.pytest.org/) + pytest-cov (80 % gate) + pytest-xdist (up to 4 processes), Pydantic AI `TestModel` / `FunctionModel`, Typer's `CliRunner` |
| Automation | [pre-commit](https://pre-commit.com/), GitHub Actions CI, Dependabot |

Why these: [ADR-0008](meta/adr/0008-pydantic-ai-gateway.md) (Pydantic AI gateway) and [ADR-0009](meta/adr/0009-engineering-standards-and-tech-stack.md) (engineering standards and tech stack).

## Roadmap

- [x] Studio: brief → script → voice → subtitles → video
- [x] Provider-agnostic LLM gateway with fallbacks and cost ledger
- [x] Engineering foundation: Pydantic AI gateway, typed models, Typer CLIs, Ruff, mypy strict, tests, CI
- [x] Hook variants: one product → N scripts with different hooks for A/B testing (`script --variants N`)
- [x] Render every hook variant (and every product) in one command (`outreel-studio batch`)
- [x] Brief from a public product URL or pasted text (`outreel-studio brief`)
- [x] Client footage in scenes, brand logo, cover image, platform presets (`--platform`) and music from a folder
- [x] Even loudness, HDR clips converted to SDR, one-picture scene preview (`outreel-studio preview`) and an optional AI label (`--ai-label`)
- [x] Agent: lead store with state history and CSV import (`outreel-agent leads`)
- [x] Agent: intro drafting and review queue (`outreel-agent draft | review | approve | reject | edit`)
- [x] Agent: suppression list (`outreel-agent unsubscribe`, `suppressions list`)
- [x] Agent: website enrichment, lead rules and scoring (`outreel-agent enrich`, `qualify`, `score`)
- [x] Agent: sample video for a lead, reviewed before rendering (`outreel-agent demo`)
- [x] Agent: approved messages as `.eml` files to send by hand (`outreel-agent export`), outcomes recorded (`mark-sent`, `mark-replied`, `won`, `lost`)
- [ ] Agent: rate-limited email with unsubscribe
- [x] Agent: triage of pasted replies (`outreel-agent triage`)
- [x] Agent: to-do list, funnel numbers and CSV export (`outreel-agent todo`, `stats`, `leads export`)
- [x] Agent: lead corrections, store backup and LLM cost per lead (`leads set-email`, `leads reopen`, `backup`, `stats`)
- [x] Prompt evaluation set (`outreel-agent eval --yes`, real billed calls)
- [x] Web interface for one operator, in Vietnamese and English (`outreel-web`)
- [x] Subtitle fonts on macOS, Linux and Windows (`OUTREEL_FONTS_DIR`, `OUTREEL_SUBTITLE_FONT`)
- [ ] Bundled open-licensed subtitle font

Details and priorities: [meta/01-product/roadmap.md](meta/01-product/roadmap.md).

## Responsible use

Outreel is for videos about products you sell or are hired to promote.

- Use only photos, footage, music and claims you have the rights to. Don't re-upload other people's videos.
- Don't invent reviews, specs or results; the script prompt is built to stay inside the brief.
- Label AI-generated content where platforms or the law require it; you decide when (`ai_label` in `product.json` or `--ai-label` adds a label to the video and caption).
- Outreach follows anti-spam law (e.g. CAN-SPAM: real sender, working unsubscribe) and platform rules (no automated DMs).

## Contributing

Issues and pull requests are welcome. Before a larger change, read [meta/](meta/README.md) and open an issue to discuss; new design decisions are recorded as ADRs in [meta/adr/](meta/adr/README.md).

```bash
uv sync                              # install every package and the dev tools
uv run pre-commit install            # optional: run the checks on each commit
```

A change is done when these pass; CI runs the same commands on every push and pull request on Python 3.11 and 3.12 on Ubuntu; the tests also run on Python 3.12 on macOS weekly and on demand ([ADR-0009](meta/adr/0009-engineering-standards-and-tech-stack.md)):

```bash
uv lock --check                      # lockfile up to date
uv run ruff check .                  # lint
uv run ruff format --check .         # format
uv run mypy                          # strict type check
uv run pytest -n auto --cov          # tests + coverage (fails below 80 %)
uv run pre-commit run --all-files    # the hooks, plus whitespace / YAML / TOML checks
```

The [`Makefile`](Makefile) wraps these in shortcuts: `make check` (lint, type, test), `make cov`, `make audit` (known vulnerabilities in the lock), `make fmt`, `make demo`, `make clean`; `make help` lists them all.

Tests never call a real LLM and need no keys or network. They include a short end-to-end render through the bundled ffmpeg with a stubbed voiceover (marker `render`). The demo render with real Edge TTS (Quick start) needs network, so it is a manual check when you touch the studio.

- [CONTRIBUTING.md](CONTRIBUTING.md): setup, code standards, commits and pull requests
- [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md): how we work together
- [SECURITY.md](SECURITY.md): report vulnerabilities privately
- [CHANGELOG.md](CHANGELOG.md): what changed

## License

[MIT](LICENSE). Dependencies keep their own licenses: notably, the ffmpeg build fetched by `imageio-ffmpeg` is GPL and `edge-tts` is LGPL. They are installed as dependencies, not shipped in this repository; if you distribute a bundle that includes them, follow their terms.
