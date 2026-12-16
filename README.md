<div align="center">

# Outreel

**Turn product photos into scroll-stopping 9:16 videos, then let an agent bring them to the people who need them.**

AI product-video studio + outreach agent, built on a provider-agnostic LLM layer (Claude, OpenRouter, DeepSeek, any OpenAI-compatible API).

![License: MIT](https://img.shields.io/badge/license-MIT-blue)
![Python](https://img.shields.io/badge/python-3.11%2B-3776AB?logo=python&logoColor=white)
![uv](https://img.shields.io/badge/managed%20with-uv-DE5FE9)
![Status](https://img.shields.io/badge/status-early%20alpha-orange)
![GPU](https://img.shields.io/badge/GPU-not%20required-success)

</div>

---

## What it does

| Part | Status | What you get |
|---|---|---|
| **Studio** (`apps/studio`) | Working | Product brief + photos → vertical video with a hook-first script, AI voiceover, word-by-word TikTok-style subtitles, scene headlines, caption and hashtags. ~30 s to render a 25 s video on a laptop. |
| **LLM gateway** (`packages/llm`) | Working | One call, many providers. Per-task routing, automatic fallback, JSON output checks, and a ledger of tokens and cost for every call. |
| **Agent** (`apps/agent`) | Planned | Finds leads, picks a product, renders a personalised demo, drafts the intro, and sorts replies, with a human approving every message that goes out. |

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
open apps/studio/examples/demo/video.mp4
```

To let an LLM write the script, add a key for at least one provider:

```bash
cp .env.example .env          # OPENROUTER_API_KEY, ANTHROPIC_API_KEY or DEEPSEEK_API_KEY
uv run outreel-llm check      # which providers are ready, which model serves each task
uv run outreel-studio script apps/studio/examples/demo/product.json   # writes script.json for you to review
```

## Architecture

```mermaid
flowchart LR
    subgraph inputs[Inputs]
        brief[product.json<br/>+ photos]
        leads[lead list<br/>CSV / exports]
    end

    subgraph agent[apps/agent · planned]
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
        visuals[photo → motion clip<br/>Pillow + ffmpeg]
        subs[word-by-word subtitles<br/>ASS / libass]
        render[final render<br/>1080×1920 H.264]
    end

    subgraph gw[packages/llm]
        router[task router<br/>+ fallbacks]
        ledger[(cost ledger)]
        p1[OpenRouter]
        p2[Anthropic]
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

- **Code first, LLM second.** Scraping, filtering, rendering and sending are plain code; the LLM only reads short, pre-trimmed text. This keeps the cost per lead around a cent.
- **Swap providers in config, never in code.** `config/llm.toml` maps each task to an ordered list of models. The first one with a key runs; failures fall through to the next.
- **A human approves what leaves the building.** Scripts are reviewed before rendering; outreach messages are approved before sending. No bot DMs on social platforms.
- **Runs on a laptop.** No GPU, no system ffmpeg, free voiceover.

The full Software Architecture Document, requirements and design decisions live in [`meta/`](meta/README.md).

## Repository layout

```
outreel/
├── config/llm.toml          providers, models, prices, task routes
├── packages/llm/            outreel-llm: provider-agnostic LLM gateway
│   ├── src/outreel_llm/     router.py · providers.py · types.py · cli.py
│   └── tests/
├── apps/studio/             outreel-studio: brief + photos → 9:16 video
│   ├── src/outreel_studio/  scriptgen · tts · visuals · subtitles · render · cli
│   └── examples/demo/
├── apps/agent/              outreel-agent: outreach pipeline (planned)
└── meta/                    product, requirements, architecture (SAD), design, ADRs
```

## Configuring LLM providers

```toml
# config/llm.toml (excerpt)
[providers.openrouter]
kind = "openai"                        # any OpenAI-compatible API
base_url = "https://openrouter.ai/api/v1"
api_key_env = "OPENROUTER_API_KEY"

[models.deepseek-flash]
provider = "openrouter"
id = "deepseek/deepseek-v4.1-flash"
price = { input = 0.30, output = 1.20, cache_read = 0.006 }   # USD per 1M tokens

[routes]
video_script = ["deepseek-flash", "deepseek-direct", "claude-opus"]   # first with a key wins
```

- Add a provider: a `[providers.x]` block with `kind = "anthropic"` or `"openai"`.
- Run everything on Claude: put a Claude model first in each route, or leave the other keys empty.
- See where the money goes:

```bash
uv run outreel-llm usage --by task
uv run outreel-llm usage --by model
```

## Studio in detail

| Step | Tool | Notes |
|---|---|---|
| Script | LLM (`video_script` route) | Hook first, benefits only from the brief, clear CTA; JSON-schema output; you edit `script.json` before rendering |
| Voiceover | Edge TTS | Free, no key; per-word timings drive the subtitles |
| Visuals | Pillow + ffmpeg `zoompan` | Product kept whole on a blurred backdrop; alternating slow zoom in/out |
| Subtitles | ASS rendered by libass | 3 words per line, current word highlighted, pop-in animation |
| Output | H.264 + AAC, 1080×1920, 30 fps | Plus `video.txt` with caption and hashtags |

More in [apps/studio/README.md](apps/studio/README.md).

## Roadmap

- [x] Studio: brief → script → voice → subtitles → video
- [x] Provider-agnostic LLM gateway with fallbacks and cost ledger
- [ ] Hook variants: one product → N videos with different hooks for A/B testing
- [ ] Brief from a product URL
- [ ] Agent: demo + intro drafting from a lead list, review queue, rate-limited email with unsubscribe
- [ ] Agent: reply triage
- [ ] Web UI
- [ ] Linux / Windows font paths

Details and priorities: [meta/01-product/roadmap.md](meta/01-product/roadmap.md).

## Responsible use

Outreel is for videos about products you sell or are hired to promote.

- Use only photos, footage, music and claims you have the rights to. Don't re-upload other people's videos.
- Don't invent reviews, specs or results; the script prompt is built to stay inside the brief.
- Label AI-generated content where platforms require it.
- Outreach follows anti-spam law (e.g. CAN-SPAM: real sender, working unsubscribe) and platform rules (no automated DMs).

## Contributing

Issues and pull requests are welcome. Before a larger change, read [meta/](meta/README.md) and open an issue to discuss. New design decisions are recorded as ADRs in [meta/adr/](meta/adr/).

```bash
uv run pytest
```

## License

[MIT](LICENSE). Dependencies keep their own licenses: notably, the ffmpeg build fetched by `imageio-ffmpeg` is GPL and `edge-tts` is LGPL. They are installed as dependencies, not shipped in this repository; if you distribute a bundle that includes them, follow their terms.
