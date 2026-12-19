# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- `outreel-studio brief <URL or text file> [-o folder] [--force]` drafts `product.json` for review (FR-S10). For a public `http`/`https` product page it downloads the page with httpx2 (user agent `outreel`, 20 s timeout, 5 MB limit), reads the title, meta description, JSON-LD product facts and visible text with Beautiful Soup, and saves up to 6 product photos (`og:image`, JSON-LD product image, large `<img>`) as `img_1.jpg` … that pass the image check. URLs with credentials and hosts with private, loopback or link-local addresses are refused, redirects included. The new `product_brief` task (routed in `config/llm.toml` like `video_script`) fills name, description, features, price, offer, audience and language only from the text. A text file gives a brief with no photos. New modules `outreel_studio.webpage` and `outreel_studio.briefgen`, `Product.save()`; `beautifulsoup4` and `httpx2` are new direct dependencies of `outreel-studio`.
- Provider kind `"openrouter"` in `config/llm.toml` (now used by the bundled `[providers.openrouter]`): OpenRouter calls are built with Pydantic AI's `OpenRouterModel`, ask for usage accounting, and the ledger records the charge OpenRouter reports (`usage.cost`, plus the upstream charge for BYOK keys) instead of the config price estimate (FR-L6). Calls whose responses report no charge are still priced from config.

### Changed

- CI: macOS tests moved out of the push workflow into `.github/workflows/macos.yml`, which runs weekly and on demand (`workflow_dispatch`) with a 30-minute timeout. GitHub often left the macOS job queued until it was cancelled, turning CI red although nothing had run. Push and pull request CI now tests Python 3.11 and 3.12 on Ubuntu only.

### Fixed

- `config/llm.toml`: a `[limits.tasks]` cap must name a task that has a `[routes]` entry. A misspelled task name used to load silently and its cap never applied; it is now a config error.
- Demo images (`apps/studio/examples/demo/make_images.py`, `make demo`) no longer need a macOS system font: text uses the font bundled with Pillow (`ImageFont.load_default(size=...)`, Aileron Regular instead of Arial Bold), so the script runs on Linux and Windows too. It takes an optional output folder argument, and a test runs it into a temporary folder and checks the four images.

## [0.2.0] - 2026-12-18

### Added

- README expanded with the architecture, plus a `meta/` folder of product and design documents (vision, requirements, roadmap, SAD, design docs, ADRs) and the MIT license.
- Development tooling as the definition of done (ADR-0009): Ruff lint and format, mypy in strict mode with the Pydantic plugin, pytest with pytest-cov, and pre-commit hooks, all configured in the root `pyproject.toml`.
- GitHub Actions CI: lint, format check, `uv lock --check`, type check, and tests on Python 3.11 and 3.12 on Ubuntu and on Python 3.12 on macOS.
- Dependabot updates for uv and GitHub Actions, weekly.
- Project standards files: `.editorconfig`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1), `SECURITY.md`, `.github/CODEOWNERS`, issue templates and a pull request template.
- `py.typed` markers in `outreel_llm`, `outreel_studio` and `outreel_agent`.
- README preview image (`docs/assets/demo-preview.png`): four frames from the rendered demo video.
- `outreel-studio` subtitle fonts on macOS, Linux and Windows: the fonts folder libass searches defaults per platform (`/System/Library/Fonts/Supplemental`, `/usr/share/fonts`, `C:/Windows/Fonts`) and can be set with `OUTREEL_FONTS_DIR`; the font family with `OUTREEL_SUBTITLE_FONT` (default `Arial Black`). Settings live in `outreel_studio.settings.StudioSettings` (pydantic-settings). A warning is logged before rendering when the font is not in the folder (libass then substitutes another font). The fonts folder is escaped for the ffmpeg filtergraph, so Windows drive letters work. Replaces the hard-coded macOS `FONTS_DIR` in `render.py`.
- `outreel-studio` checks the product images before any LLM call, TTS or rendering (`outreel_studio.images.check_images`): each image is opened and fully decoded with Pillow; a missing file, a folder or a file that is not a readable image exits with status 1 and one message listing every bad image (`Product images cannot be used:`), and an image whose shorter side is under 400 px logs a warning but still renders. `render()` runs the same check. Replaces the existence-only `Missing product images:` check.
- `outreel-studio render` and `make` take `--voice NAME` and `--rate ±N%` to replace the script's Edge TTS voice and speaking rate for one run; `script.json` is not changed. A rate that is not a signed percentage (`+8%`, `-5%`) or an empty voice is a usage error (exit status 2) before any LLM call or rendering.
- `outreel-studio voices [--locale en-US|en] [--gender Female|Male]` prints the available Edge TTS voices (`edge_tts.list_voices`) as a table of name, gender, locale and personalities, so a `--voice` value can be picked without leaving the CLI. Locale matching ignores case and accepts a language alone; a failed request or no matching voice exits with status 1, an unknown gender with status 2. New module `outreel_studio.voices`; `aiohttp` and `rich`, already installed through `edge-tts` and `outreel-llm`, are now declared as direct dependencies of `outreel-studio`.
- `outreel-studio render --dry-run` checks the brief, script and images (with `--voice` / `--rate` applied), then prints a table of scenes (number, image file, headline, word count, estimated seconds) and an `Estimated total: N s (S scenes, VOICE at RATE)` line, without calling Edge TTS or ffmpeg or writing any file. Lengths are estimated at about 2.6 words per second, scaled by the rate, plus the 0.25 s gap after each scene. New module `outreel_studio.plan`.
- `outreel-studio render` and `make` take `--aspect 9:16|1:1|16:9` (default `9:16`): 1080×1920, 1080×1080 or 1920×1080 output (FR-S12). Frame composition, the zoom clips and the ASS subtitles (`PlayResX`/`PlayResY`, font sizes, outlines, margins) follow the chosen layout, so the headline, product and subtitle bands never overlap; `render --dry-run` also prints an `Output: ASPECT, WxH` line. New module `outreel_studio.layout`; `visuals.compose_frame`, `visuals.make_clip`, `subtitles.header`, `subtitles.write_ass` and `render()` take the layout or aspect, defaulting to 9:16 (the removed `visuals.W` / `visuals.H` constants are `layout.DEFAULT_LAYOUT.size`). An unknown aspect is a usage error (exit status 2).
- `outreel-studio script <brief> --variants N` (1–5, default 1) writes hook variants (FR-S9): with N above 1, one `video_script` LLM call returns N scripts that differ in the hook (scene 1) and angle, saved as `script.v1.json` … `script.vN.json` next to the brief or in the `-o` folder. The output model (`ScriptVariants`) fixes the count in its schema and rejects repeated hooks, so either mistake is sent back to the model once. New `scriptgen.generate_variants` and `VARIANTS_SYSTEM`; a `--variants` outside 1–5 is a usage error (exit status 2).
- `outreel-llm` daily spending caps (FR-L8): optional `[limits]` in `config/llm.toml` with `daily_usd` (all tasks) and `[limits.tasks]` (`task = USD`), counted per UTC day from the ledger. Before each call the gateway sums today's ledger cost; once a cap is reached `LLM.generate` raises `BudgetExceeded` (a subclass of `LLMError`, exported from `outreel_llm`, with a one-line message) without calling any model, so `outreel-studio script` / `make` exit with status 1. The call that crosses a cap still completes. `[limits]` without a `[ledger] path` is a config error. `outreel-llm usage --today` shows only today's calls plus spending against each cap. New `ledger.today()`, `ledger.on_day()`, `ledger.spent()` and `UsageRecord.day`.
- `outreel-llm ping [TASK]` (FR-L9) checks that keys work with one tiny request through the task's route (default `default`; an unknown task uses the default route with a note on stderr) and prints which model answered, latency, tokens, cost and the reply. It is a real call: billed by the provider, written to the ledger and subject to the `[limits]` caps; no key, a reached cap or a failed call exits with status 1. New `LLM.ping(task)` returns the reply and its `UsageRecord`.
- `outreel-llm usage --since YYYY-MM-DD` counts only calls on or after that UTC day (inclusive; rows whose time cannot be parsed are left out), and `--json` prints the totals as one JSON object (`by`, `since`, `day`, `groups` with `key` / `calls` / `input_tokens` / `output_tokens` / `cost_usd`, `total`, and `caps` with `--today`) for scripts. `--since` works with `--by` and `--json`; a malformed date or `--since` together with `--today` is a usage error (exit status 2). New `ledger.since()`, `ledger.group()`, `ledger.Totals` and `ledger.GroupTotals`.
- Hermetic end-to-end render test (`apps/studio/tests/test_render_e2e.py`, pytest marker `render`): two scenes rendered at 9:16 with the bundled ffmpeg and a stubbed Edge TTS (sine-tone MP3 and fake word timings), then probed for 1080×1920, H.264, AAC and duration; runs in CI on Ubuntu and macOS without depending on a specific font. `render.py` is no longer excluded from coverage.
- Unit tests for `outreel_studio`: models, subtitles, frame composition, script generation with a fake model and the CLI with `typer.testing.CliRunner`; no network, keys or real renders.
- Root `Makefile` with documented developer targets, all run through uv: `help` (default), `install`, `fmt`, `lint`, `type`, `test`, `cov`, `check` (lint, type, test), `demo` (demo images and render) and `clean` (caches, coverage files, `*_work/` folders, demo outputs).

### Changed

- Existing code formatted with Ruff, given Google-style docstrings and full type hints; behaviour unchanged.
- `outreel-llm` rebuilt on Pydantic AI (ADR-0008): Pydantic v2 config models (`config.py`), pydantic-settings for `OUTREEL_*` settings and `SecretStr` key lookup (`settings.py`), a model factory that passes every base URL and key explicitly (`models.py`), `FallbackModel` routing and the new `LLM.generate(task, instructions=, prompt=, output_type=)` API returning a validated Pydantic object (`gateway.py`), a thin JSONL ledger with `UsageRecord` (`ledger.py`), Rich logging (`log.py`) and a Typer CLI (`cli.py`). The old `complete()` / `json()` API and `router.py`, `providers.py`, `types.py` are removed; errors are now `LLMError` (with `NoProviderAvailable` as a subclass).
- `config/llm.toml`: `json = "schema" | "object" | "prompt"` replaced by `output = "native" | "tool" | "prompted"`; `anthropic_fallbacks` removed (`FallbackModel` covers fallbacks); `effort` now maps to Pydantic AI's `anthropic_effort`.
- `outreel-studio` script generation calls `llm.generate` with a Pydantic `ScriptDraft` output model.
- Ledger cost uses config prices; OpenRouter's reported charge is not exposed by Pydantic AI's OpenAI chat model yet (FR-L6 marked in progress).
- `outreel-llm` tests rewritten with Pydantic AI `TestModel` / `FunctionModel`: no network, no keys.
- `outreel-studio` models (`Product`, `Scene`, `Script`) are Pydantic v2 models with the same fields, defaults and JSON shape; unknown keys are rejected. `Script.validate()` is renamed `Script.check_images()` (same checks and messages). `Script.from_dict()` is removed (use `Script.model_validate()`).
- `outreel-studio` command line rebuilt on Typer (`script`, `render`, `make`, same arguments and defaults) with a global `--log-level/-v` option; invalid briefs or scripts, missing images and missing API keys exit with status 1 and one message. Render progress is logged (stderr) instead of printed; result paths stay on stdout. `python-dotenv` is no longer a studio dependency (keys are read by `outreel-llm`).
- Demo `script.json` rewritten in the exact format `Script.save()` produces (same content).
- `outreel-llm` (`check`, `usage`) and `outreel-studio` (`script`, `make`) report a missing or invalid `config/llm.toml` as one line on stderr naming the file and the problem (TOML syntax error with line and column, or validation errors summarised as `location: message`) and exit with status 1, instead of showing a traceback. `LLM.load` and `LLMConfig.from_toml` raise the new `outreel_llm.ConfigError` (a `ValueError`); `find_config()` raises it instead of `FileNotFoundError`.
- `pytest --cov` fails below 80 % total coverage (`fail_under` in `pyproject.toml`), locally and in CI.
- Docs: README, `apps/studio/README.md`, `apps/agent/README.md` and `meta/` brought in line with the new stack: CI, Ruff, mypy and Pydantic AI badges, a Tech stack section (ADR-0008, ADR-0009), the real repository layout, the `output = ...` config key, Typer commands and options, the global `--log-level/-v` flag, exit codes, logging on stderr, Pydantic data models, the testing approach (Pydantic AI `TestModel` / `FunctionModel`), fallback and retry behaviour, OpenRouter cost status (FR-L6) and an Engineering foundation roadmap item. New `packages/llm/README.md` documents the `outreel_llm` public API, config keys and CLI.

## [0.1.0] - 2026-12-16

### Added

- First version of the uv workspace: `outreel-llm` (one call interface for every task, per-task routes with fallbacks across providers, a JSONL cost ledger and the `outreel-llm check` / `usage` commands), `outreel-studio` (product brief to script, Edge TTS voiceover, word-by-word subtitles and a 1080×1920 H.264/AAC video with the bundled ffmpeg; `script`, `render` and `make` commands) and a README-only `apps/agent` skeleton.

[Unreleased]: https://github.com/williamdomm/outreel/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/williamdomm/outreel/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/williamdomm/outreel/releases/tag/v0.1.0
