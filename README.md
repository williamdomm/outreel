# Outreel

AI product videos, plus an outreach agent that finds clients and sends each one a demo made for them.

```
outreel/
├── config/llm.toml      which provider and model serves each task
├── packages/llm/        outreel-llm: one interface over Anthropic, OpenRouter and any OpenAI-compatible API
├── apps/studio/         outreel-studio: product brief + photos -> 9:16 video
└── apps/agent/          outreel-agent: lead finding and outreach (work in progress)
```

## Setup

Needs [uv](https://docs.astral.sh/uv/). No GPU and no system ffmpeg: ffmpeg comes bundled through `imageio-ffmpeg`.

```bash
uv sync
cp .env.example .env    # add a key for at least one provider
uv run outreel-llm check
```

## Switching LLM providers

Everything is in `config/llm.toml`:

- **providers**: OpenRouter, Anthropic and DeepSeek are set up. Add any OpenAI-compatible API with `kind = "openai"` and a `base_url`.
- **models**: an alias, the provider's model id, and the price used for cost tracking.
- **routes**: task -> ordered list of models. The first one with a key runs; if it fails, the next one is tried.

To move every task to Claude, put `claude-opus` first in each route, or just leave `OPENROUTER_API_KEY` empty. Each call is logged with tokens and cost:

```bash
uv run outreel-llm usage            # by task
uv run outreel-llm usage --by model
```

## Studio

```bash
uv run python apps/studio/examples/demo/make_images.py
uv run outreel-studio render apps/studio/examples/demo/product.json apps/studio/examples/demo/script.json
```

Details in [apps/studio/README.md](apps/studio/README.md).
