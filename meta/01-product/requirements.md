# Requirements

Status: ✅ done · 🚧 in progress · ⏳ planned. Priority: **M** must · **S** should · **C** could.

## Functional requirements

### Studio (video generation)

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-S1 | Accept a product brief (`product.json`: name, description, features, price, offer, audience, tone, language, target length, images) | M | ✅ |
| FR-S2 | Generate a script: a hook scene first, benefit scenes using only facts from the brief, a CTA scene last | M | ✅ |
| FR-S3 | Save the script as editable JSON and render only from that file, so a person can review it | M | ✅ |
| FR-S4 | Voiceover from the script, with per-word timings | M | ✅ |
| FR-S5 | Word-by-word subtitles with the current word highlighted; optional headline per scene | M | ✅ |
| FR-S6 | Turn each product photo into a motion clip without cropping the product | M | ✅ |
| FR-S7 | Output 1080×1920 (default) H.264/AAC MP4 plus a caption-and-hashtags text file | M | ✅ |
| FR-S8 | Optional background music, ducked under the voice and faded out: `--music` on `render` and `make` takes a file, or a folder from which each product always gets the same track (stable hash, logged); a track that cannot be read is an error before any work | S | ✅ |
| FR-S9 | Hook variants: `script --variants N` (1–5, default 1) asks the `video_script` model, in one call, for N scripts that differ in the hook (scene 1) and angle and writes `script.v1.json` … `script.vN.json` next to the brief (or in the `-o` folder); variants that open with the same line or the wrong number of variants are sent back to the model once. Each variant is reviewed, then rendered with `render` or all at once with `batch` (FR-S19) | S | ✅ |
| FR-S10 | Build the brief from a product URL or pasted description: `brief <URL or text file> [-o folder]` fetches a public `http`/`https` page (user agent `outreel`, 20 s timeout, 5 MB page limit, private, loopback and link-local addresses refused, also inside NAT64 or IPv4-compatible IPv6 addresses, redirects included; the connection goes to the address that was checked, so DNS rebinding cannot reach a private host; no cookies kept), reads its text, JSON-LD product facts and photo candidates (`og:image`, JSON-LD product image, `<img>` not declared under 400 px), saves up to 6 photos that pass the image check (refusing, without `--force`, a folder that already has `img_1` … `img_6` photos), and asks the `product_brief` model for a `product.json` filled only from that text, for human review. A text file gives a brief with no photos | S | ✅ |
| FR-S11 | Use client footage, not only stills: the brief's `images` may also list `.mp4`, `.mov` and `.webm` clips. A scene that points at a clip shows it muted, fitted like a photo on the blurred backdrop, cut off or looped to the scene's length; a clip ffmpeg cannot read is an error with the bad photos, before any work; works in `render`, `--dry-run`, `make` and `batch` | C | ✅ |
| FR-S12 | Other aspect ratios: `--aspect 9:16\|1:1\|16:9` on `render` and `make` (1080×1920, 1080×1080, 1920×1080); frame, zoom clips and subtitle layout scale so text stays clear of the product | C | ✅ |
| FR-S13 | Subtitle font and fonts folder configurable (`OUTREEL_SUBTITLE_FONT`, `OUTREEL_FONTS_DIR`), with a per-platform default folder on macOS, Linux and Windows and a warning when the font cannot be found | S | ✅ |
| FR-S14 | Check every product image before any LLM call, TTS or rendering: a missing or unreadable image is an error listing all bad images; an image under 400 px on its shorter side is a warning | S | ✅ |
| FR-S15 | Override the script's Edge TTS voice and rate for one run (`--voice`, `--rate` on `render` and `make`) without editing `script.json`; a rate not in the `+N%` / `-N%` form is a usage error | S | ✅ |
| FR-S16 | List the available Edge TTS voices as a table, filtered by locale or language and by gender (`outreel-studio voices`) | C | ✅ |
| FR-S17 | Preview a render without making it (`render --dry-run`): check the brief, script and images, then show each scene's image, headline, word count and estimated length (~2.6 words/s scaled by the rate, plus the scene gap) and the estimated total, with no TTS or ffmpeg | S | ✅ |
| FR-S18 | Re-rendering after a small script edit only speaks the scenes that changed: each scene's MP3 and word timings are cached in a folder (`OUTREEL_CACHE_DIR`, default the platform's user cache folder via platformdirs), keyed by a hash of the text, voice, rate and Edge TTS version; only speech that was received and decoded is stored; `--no-cache` on `render` and `make` speaks every scene and stores nothing | S | ✅ |
| FR-S19 | Render every reviewed script under a folder in one command (`batch <folder> [--aspect] [--jobs N] [--force] [--no-cache]`): each `script.json` / `script.vN.json` next to a `product.json` becomes `video.mp4` / `video.vN.mp4` beside it; a readable video newer than its brief, script and images and of the requested aspect ratio is skipped unless `--force`; up to N videos render at once; a failure does not stop the others; scripts in one folder that would write the same video (`script.v1.json` and `script.v01.json`) are none of them rendered and are reported as failed; a summary table lists rendered, skipped and failed videos with reasons, and the exit status is 1 if any failed | S | ✅ |
| FR-S20 | Every render (`render`, `make`, `batch`) also writes SubRip subtitles `<video stem>.srt` beside the video (`video.mp4` → `video.srt`, `video.v1.mp4` → `video.v1.srt`), UTF-8, cues numbered from 1 with `HH:MM:SS,mmm` timestamps, built from the same per-scene word timings as the burned-in subtitles: at most 7 words or 2.5 s per cue and never across a scene boundary; it is written to `<stem>.part.srt` and renamed only when the encode succeeds, so a failed render leaves no new `.srt`; `batch` renders a video again when its `.srt` is missing | S | ✅ |
| FR-S21 | Every render (`render`, `make`, `batch`) also writes a cover image `<video stem>.cover.jpg` at the video's full size, for use as the platform thumbnail: the first scene's photo with its headline (if it has one) in the video's layout and font; it is put in place only when the encode succeeds, and `batch` renders a video again when its cover is missing | S | ✅ |
| FR-S22 | Optional brand logo as a watermark on the video and the cover: `logo`, `logo_corner` (default `top-right`) and `logo_opacity` (default 0.85) in `product.json`, overridden for one run by `--logo`, `--logo-corner` and `--logo-opacity` on `render`, `make` and `batch`; drawn above the headline or below the subtitles, so clear of the headline, product and subtitle bands at every aspect ratio; a missing, unreadable or fully transparent logo is an error before any work; `batch` renders a video again when the wanted logo, corner or opacity differs from the one it was made with | S | ✅ |
| FR-S23 | Platform presets: `--platform tiktok\|reels\|shorts\|feed\|youtube` on `render`, `make` and `batch` picks the aspect ratio (`--aspect` wins) and warns when the video, or the `--dry-run` estimate, is longer than the preset's limit. The limits are editable working defaults in one table, not verified platform rules | S | ✅ |

### LLM gateway

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-L1 | One call interface for all tasks, independent of provider | M | ✅ |
| FR-L2 | Providers, models and keys set in a config file; no code change to switch | M | ✅ |
| FR-L3 | Per-task route: ordered list of models; skip models without a key; fall back on failure | M | ✅ |
| FR-L4 | Structured output validated by Pydantic against the caller's output model (nested fields included), with a corrective retry that sends the validation errors back to the model | M | ✅ |
| FR-L5 | Ledger of tokens, cost, latency per call; summaries by task, model, provider, from a given UTC day (`--since`), as a table or JSON (`--json`) | M | ✅ |
| FR-L6 | Prefer the provider-reported charge (e.g. OpenRouter) over estimated cost | S | ✅ |
| FR-L7 | Batch mode for non-urgent bulk work at discounted rates | C | ⏳ |
| FR-L8 | Spending cap per day / per task; `usage --today` shows today's spending against each cap | S | ✅ |
| FR-L9 | Check that keys work with one tiny real request through a task's route, showing the model that answered, latency, tokens and cost (`outreel-llm ping`) | C | ✅ |

FR-L6 note: providers with `kind = "openrouter"` are built as Pydantic AI's `OpenRouterModel`, which puts OpenRouter's `usage.cost` into `provider_details["cost"]`; the ledger records that charge (plus the upstream charge for BYOK keys) for each response that carries one. Every other response, from any provider, is priced from `config/llm.toml` with its own token usage and the price of the model that produced it; the call's cost is the sum over all its requests.

### Agent (outreach)

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-A1 | Import leads from CSV and exports of analytics tools. Done: `outreel-agent leads import <csv>` reads `name`, `website` and optional `email`, `niche` columns from a comma-, semicolon- or tab-separated file (delimiter detected), validates each row (a `name` or `niche` with a line break or another control or format character, such as a zero-width space, is invalid; tabs and other runs of whitespace become one space), skips a row whose normalised website domain is already stored or repeats an earlier row, skips a row on the suppression list (FR-A3), and reports imported, duplicate, suppressed and invalid rows (with line numbers); other columns are not stored. Exports of analytics tools: not yet | M | 🚧 |
| FR-A2 | Enrich a lead from its public website: products, images, public contact. Done: `outreel-agent enrich <id>` or `--all-new` reads the one page a lead was imported with, through the FR-S10 fetcher and honouring `robots.txt`, and stores title, description, up to 4,000 characters of text (email addresses removed), up to 20 JSON-LD products and photo URLs, and a business mailbox (`info@` and the like at the lead's domain, or one named after the business; never an address that looks like a person's), which becomes the lead's email when it has none. The lead moves to `enriched`, or to `skipped` with the reason; an unreachable site leaves it `new` unless `--skip-unreachable` | M | ✅ |
| FR-A3 | Rule-based filter: niche, has contact, not contacted before, not unsubscribed. Done (unsubscribed): a suppression list in the lead store (email addresses lower-cased, domains normalised like lead websites); `outreel-agent unsubscribe <email\|domain> [--reason TEXT]` adds an entry and moves matching leads in `approved`, `sent` or `replied` to `unsubscribed` (other states kept, logged); `suppressions list` prints it; `draft` and `approve` refuse a lead whose email is suppressed or whose website domain or email domain is a suppressed domain or a subdomain of one, and `leads import` skips such rows and reports them as suppressed. Done (rules): `outreel-agent qualify [--niche NAME] [--dry-run]` moves each `enriched` lead to `qualified`, or to `skipped` with every broken rule in its history: niche in the allowed list (`--niche` or `OUTREEL_ALLOWED_NICHES`; any niche when unset), email address present, not suppressed, and no lead with the same address or a parent or sub domain that is chosen, contacted or rejected | M | ✅ |
| FR-A4 | Score leads and pick the product to demo (LLM, `lead_score`). Done: `outreel-agent score <id>` or `--all` (qualified leads without a score) sends the stored name, website, niche and website data, without the email address, and stores a validated score 0-100, a one-sentence reason and a product that the site names (checked in code; the reason is not); the lead stays `qualified`. `leads list --sort score` lists the best first | S | ✅ |
| FR-A5 | Render a personalised demo with the studio. Done: `outreel-agent demo <id> [--product NAME] [--force]` builds a brief for a `qualified` lead from its stored website data (no LLM), downloads the product's photos (`robots.txt` honoured), writes the script (`video_script`) and stops for operator review; `--render` renders the reviewed script and moves the lead to `demoed`; `draft` uses that video by default. A demo is a sample for that lead only | M | ✅ |
| FR-A6 | Draft an intro from a fixed template plus a few personalised sentences (`outreach_message`). Done: `outreel-agent draft <lead-id> [--demo video.mp4]` (default: the lead's own demo from FR-A5) asks the `outreach_message` route for a validated subject, opening line and 2-3 sentences built from the lead's stored name, website and niche, renders them into a Jinja2 plain-text template that always ends with a real-sender line (`OUTREEL_SENDER_NAME`, `OUTREEL_SENDER_ADDRESS` postal address; drafting refuses to start without them) and the `%UNSUBSCRIBE_URL%` placeholder, saves the draft as pending and moves the lead to `drafted`. Personalisation uses only the CSV data; the website data of FR-A2 is not used yet | M | ✅ |
| FR-A7 | Review queue: approve, edit or reject each message before sending. Done: `outreel-agent review` prints every pending draft in full; `approve <id>` and `reject <id> [--reason]` close the draft and move the lead to `approved` / `rejected` in the same transaction, logged and kept in the lead's history; `edit <id>` opens the draft in `$VISUAL`/`$EDITOR` and refuses to save it without the subject, sender line or unsubscribe placeholder. Nothing is sent | M | ✅ |
| FR-A8 | Send approved emails with rate limits, a real sender and a working unsubscribe link. Done: `outreel-agent export <folder>` writes one `.eml` message per approved, unsent draft (sender from `OUTREEL_SENDER_NAME`, `OUTREEL_SENDER_ADDRESS` and `OUTREEL_SENDER_EMAIL`; opt-out line and `List-Unsubscribe` header, both by email; demo attached), checking the suppression list again; the operator sends it from their own mail client. A daily cap limits exports (FR-A9). Not yet: sending from outreel with rate limits, an unsubscribe web link | M | 🚧 |
| FR-A9 | Track every lead's state (new → demoed → contacted → replied → won/lost/unsubscribed). Done: a SQLite lead store (SQLAlchemy ORM, `data/agent.db` by default, `--db` or `OUTREEL_AGENT_DB`) holds each lead's current state and an append-only history (SQLite triggers refuse updates and deletes) of every state change with a UTC time and a note; moves follow the [pipeline state diagram](../02-architecture/agent-pipeline.md); `leads list [--state S]` and `leads show <id>` print them. Every store transaction takes the write lock (`BEGIN IMMEDIATE`), so parallel commands cannot decide one draft twice. `draft`, `approve` and `reject` move leads (`new`/`demoed` → `drafted` → `approved`/`rejected`). `mark-sent`, `mark-replied`, `won` and `lost <lead-id> [--note]` record what happened after sending by hand, and `unsubscribe` an opt-out; `mark-sent` is refused beyond `OUTREEL_DAILY_SEND_CAP` (default 20) leads per UTC day | M | ✅ |
| FR-A10 | Sort replies and draft answers (`reply_triage`); escalate buying signals to the operator | S | ⏳ |

## Non-functional requirements

| ID | Requirement | Measure |
|---|---|---|
| NFR-1 Cost | LLM cost per lead through the full pipeline | ≤ $0.01 at default routes |
| NFR-2 Performance | Render time for a 30 s video on an Apple-silicon laptop | ≤ 60 s |
| NFR-3 Portability | Runs without GPU or a system ffmpeg install | `uv sync` is the only setup |
| NFR-4 Resilience | One provider down must not stop a task | Automatic fallback along the route |
| NFR-5 Vendor independence | Changing provider or model | Config edit only |
| NFR-6 Privacy | Prompts sent only to providers the operator configured; OpenRouter set to providers that do not train on prompts; keys only in `.env` | Reviewed in config |
| NFR-7 Compliance | No re-upload of third-party video; no automated social DMs; email meets CAN-SPAM; AI-content labels where required | Enforced by design ([ADR-0006](../adr/0006-human-in-the-loop-and-compliance.md)) |
| NFR-8 Observability | Every LLM call traceable to task, model and cost | Ledger + `outreel-llm usage` |
| NFR-9 Testability | Core logic testable without network or keys | Pydantic AI test models (`TestModel`, `FunctionModel`) in tests |

### Engineering requirements

Standards and tools are set in [ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md). Each row is a gate that must hold on every pull request.

| ID | Requirement | Measure |
|---|---|---|
| NFR-10 Lint | No lint findings (Ruff rule set in `pyproject.toml`, pydocstyle with Google convention) | `uv run ruff check .` exits 0 |
| NFR-11 Format | All Python formatted by the Ruff formatter, line length 100 | `uv run ruff format --check .` exits 0 |
| NFR-12 Types | mypy strict passes on every package's `src/` and tests, with the Pydantic plugin; untyped third-party modules declared in config, no blanket `type: ignore` | `uv run mypy` exits 0 |
| NFR-13 Test coverage | Line coverage of `outreel_llm` ≥ 85 %; combined `outreel_llm` + `outreel_studio` + `outreel_agent` ≥ 80 % (network-bound `tts.py` excluded; `render.py` covered by a hermetic end-to-end render with the bundled ffmpeg and a stubbed TTS) | `uv run pytest --cov` with `fail_under = 80` in `pyproject.toml` |
| NFR-14 Hermetic tests | Unit tests need no network, no API keys and no real LLM call; the full suite runs in under 60 s on a laptop | Pydantic AI test models; CI has no secrets; pytest-socket (`--disable-socket --allow-unix-socket` in `addopts`) fails any test that opens a network socket, checked by `packages/llm/tests/test_no_network.py` |
| NFR-15 Continuous integration | Every push and pull request runs lint, format check, type check and tests on Python 3.11 and 3.12 on Ubuntu; the tests also run on Python 3.12 on macOS weekly and on demand | GitHub Actions workflows green |
| NFR-16 Reproducible dependencies | Dependencies locked; updates proposed automatically; new libraries are maintained, widely used and typed; no locked package has a known vulnerability | `uv lock --check` in CI; Dependabot for uv and GitHub Actions; pip-audit on the lock on every push and pull request and weekly (`audit.yml`, `make audit`) |
| NFR-17 Secrets hygiene | Keys only from the environment or `.env`, held as `SecretStr`, never logged or written to the ledger; provider base URLs always passed from config, never inherited from the shell | Code review; tests assert keys are absent from logs and ledger |
| NFR-18 Documentation | Public modules, classes and functions have Google-style docstrings; README and `meta/` change in the same pull request as the code they describe | Ruff `D` rules; PR template checklist |
| NFR-19 Change history | Conventional Commits; `CHANGELOG.md` (Keep a Changelog) updated under `Unreleased` for user-visible changes | PR template checklist |
