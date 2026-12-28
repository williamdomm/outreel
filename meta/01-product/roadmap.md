# Roadmap

Ordered by what most improves the chance of landing the first paying clients.

## Done: 0.1.0 (2026-12-16)

- Studio: brief → script → voice → subtitles → video (FR-S1…S8)
- LLM gateway with routes, fallbacks and cost ledger (FR-L1…L5)

## Done: 0.2.0 (2026-12-18)

- **Engineering foundation** (NFR-10…19, [ADR-0008](../adr/0008-pydantic-ai-gateway.md), [ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md)): gateway rebuilt on Pydantic AI, Pydantic models for config and studio files, Typer command lines with Rich logging, Ruff, mypy strict, hermetic pytest suite with an 80 % coverage gate and an end-to-end render test, pre-commit, GitHub Actions CI, Dependabot and a `Makefile`
- Hook variant scripts (FR-S9): `outreel-studio script <brief> --variants N`
- Other aspect ratios (FR-S12): `--aspect 9:16|1:1|16:9`
- Subtitle fonts on macOS, Linux and Windows (FR-S13), image checks before any work (FR-S14), `--voice` / `--rate` overrides (FR-S15), `outreel-studio voices` (FR-S16), `render --dry-run` (FR-S17)
- Spending caps per day and per task (FR-L8); `outreel-llm ping`; `outreel-llm usage --today`, `--since` and `--json` (FR-L5)

## Done: 0.3.0 (2026-12-19)

- **Agent, first commands**: lead store and CSV import (`outreel-agent leads import | list | show`, CSV part of FR-A1, store of FR-A9, [ADR-0010](../adr/0010-sqlite-sqlalchemy-lead-store.md)); intro drafts and the review queue (`outreel-agent draft | review | approve | reject | edit`, FR-A6, FR-A7)
- `outreel-studio brief` from a product URL or pasted text (FR-S10); per-scene voiceover cache, so a re-render only speaks changed scenes (FR-S18); `outreel-studio batch` renders every script under a folder (FR-S19)
- Provider-reported cost for OpenRouter (FR-L6); spending caps must name a routed task
- Demo images without macOS fonts; macOS tests moved to a weekly workflow; a pip-audit dependency audit in CI and `make audit` (NFR-16)

## Done: 0.4.0 (2026-12-20)

- **Agent**: a suppression list with `outreel-agent unsubscribe` and `suppressions list`; `draft`, `approve` and `leads import` skip suppressed leads (unsubscribed part of FR-A3); CSV import detects semicolon- and tab-separated files (FR-A1); lead fields must be one line without control characters; store writes are serialised so two commands cannot race
- **Studio**: SubRip `.srt` subtitles next to every video (FR-S20); safer `brief` downloads (DNS-rebinding-safe connections, existing photos never overwritten); partial videos never left under the output name; corrupt cached voiceovers spoken again; clear one-line errors for failed voiceovers, ffmpeg failures and non-UTF-8 briefs
- **LLM gateway**: each response priced by the model that produced it; a damaged ledger line is a clear error; a paid answer is kept when the ledger cannot be written
- **All command lines**: `--version`, the global `-v/--log-level` option on `outreel-llm`, a one-line error for an unknown log level; a test suite that cannot open network sockets (NFR-14) and a test that keeps the version and CHANGELOG in step

## Done: 0.5.0 (2026-12-22)

- **Agent, from lead list to sorted reply**: website enrichment, lead rules and scoring (`outreel-agent enrich | qualify | score`, FR-A2, A3, A4); a reviewed sample video per lead (`demo`, FR-A5); approved messages as `.eml` files that the operator sends by hand (`export`, part of FR-A8); outcomes under a daily cap (`mark-sent | mark-replied | won | lost`, FR-A9); triage of pasted replies (`triage`, FR-A10); funnel numbers and CSV export (`stats`, `leads export`); suppressed domains cover their subdomains and `unsubscribe` also stops approved leads
- **Studio**: client footage in scenes (FR-S11), cover image (FR-S21), brand logo (FR-S22), platform presets (FR-S23), music from a folder (FR-S8)
- **All packages**: JSON log lines (`OUTREEL_LOG_FORMAT=json`, NFR-8), a test that keeps `.env.example` complete (NFR-18), a cost ledger that recovers from a line cut short by a crash

## Done: 0.6.0 (2026-12-23)

- **Agent, daily work**: `todo` lists what waits for the operator; `leads set-email` and `leads reopen` correct a lead by hand (FR-A9); `leads import --map` reads exports with other headers (FR-A1); `backup` copies the store; intros use the website's description and products (FR-A6); `leads show` and `stats` report the LLM cost per lead (NFR-1)
- **Studio**: even loudness (FR-S24), HDR clips converted to SDR (FR-S25), `preview` of every scene in one picture (FR-S26), optional AI label (FR-S27), music in `batch` (FR-S8), `--no-logo` (FR-S22)
- **LLM gateway and prompts**: a time limit per request (FR-L10); a prompt evaluation set, `outreel-agent eval` (FR-L11), not yet run against real models
- **All packages**: tests run in parallel (NFR-14); fixes for international domains, opt-out phrases, untrusted website text and renders over source files

## Next: "demo in every first message"

1. **Hook variants, rendering** (FR-S9, FR-S19): one product, several hooks, doubling as an A/B-testing offer. Scripts are done (0.2.0); done (0.3.0): `outreel-studio batch <folder>` renders every variant (and every product) in one command.
2. **Agent, first slice** (FR-A1, A5, A6, A7, A9): lead list in, personalised demo and drafted intro out, review queue, lead tracker. Sending stays manual. Done (0.3.0): SQLite lead store with append-only state history and `outreel-agent leads import | list | show` (CSV part of FR-A1, store of FR-A9); `outreel-agent draft <lead-id> [--demo video.mp4]` and the review queue `review | approve | reject | edit` (FR-A6, FR-A7). Done (0.5.0): rendering the demo from the agent (`outreel-agent demo`, FR-A5).
3. **Brief from URL or pasted text** (FR-S10): cut preparation time per lead to minutes. Done (0.3.0): `outreel-studio brief <URL or text file> -o folder`.

Exit criterion: 100 leads taken through the pipeline; reply rate measured.

## Then: "run it every day"

- Rate-limited email sending with unsubscribe (FR-A8). Done (0.5.0): approved drafts exported as `.eml` files that the operator sends by hand (`outreel-agent export`) under a daily cap, and their outcome recorded (`mark-sent | mark-replied | won | lost`, FR-A9)
- Done (0.5.0): funnel numbers and reply rate (`outreel-agent stats`), leads as CSV (`outreel-agent leads export`)
- Done (0.5.0): triage of pasted replies with a suggested answer (`outreel-agent triage`, FR-A10)
- Done (0.5.0): website enrichment, rule filters and lead scoring (FR-A2, A3, A4: `outreel-agent enrich | qualify | score`)

## Later

- Bundle an open-licensed subtitle font so every platform renders the same look without installing Arial Black
- Batch LLM mode (FR-L7)
- Web interface for several people (login, job queue); white-label mode for agencies. Done (Unreleased): the local interface for one operator (`outreel-web`, FR-U1…U5, [ADR-0011](../adr/0011-local-web-interface.md))
- Hook performance records per niche: which hooks won, fed back into script prompts
