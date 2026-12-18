# Roadmap

Ordered by what most improves the chance of landing the first paying clients.

## Now: v0.1 (done)

- Studio: brief → script → voice → subtitles → video (FR-S1…S8)
- LLM gateway with routes, fallbacks and cost ledger (FR-L1…L5; FR-L6 in progress)
- Subtitle fonts on macOS, Linux and Windows: per-platform fonts folder, `OUTREEL_FONTS_DIR` and `OUTREEL_SUBTITLE_FONT`, warning when the font is missing
- **Engineering foundation** (done, NFR-10…19, [ADR-0008](../adr/0008-pydantic-ai-gateway.md), [ADR-0009](../adr/0009-engineering-standards-and-tech-stack.md)): gateway rebuilt on Pydantic AI, Pydantic models for config and studio files, Typer command lines with Rich logging, Ruff, mypy strict, hermetic pytest suite with an 80 % coverage gate, pre-commit, GitHub Actions CI and Dependabot

## Next: v0.2, "demo in every first message"

1. **Hook variants** (FR-S9): one product, several hooks. Doubles as an A/B-testing offer. Scripts done: `outreel-studio script <brief> --variants N` writes `script.v1.json` … `script.vN.json` from one LLM call; still to do: render every variant in one command.
2. **Agent, first slice** (FR-A1, A5, A6, A7, A9): lead list in, personalised demo and drafted intro out, review queue, lead tracker. Sending stays manual.
3. **Brief from URL or pasted text** (FR-S10): cut preparation time per lead to minutes.

Exit criterion: 100 leads taken through the pipeline; reply rate measured.

## Then: v0.3, "run it every day"

- Rate-limited email sending with unsubscribe (FR-A8)
- Website enrichment and rule filters (FR-A2, A3), lead scoring (FR-A4)
- Spending caps (FR-L8, done)

## Later

- Reply triage (FR-A10)
- Client footage support (FR-S11), other aspect ratios (FR-S12, done)
- Bundle an open-licensed subtitle font so every platform renders the same look without installing Arial Black
- Batch LLM mode (FR-L7)
- Web UI; white-label mode for agencies
- Hook performance records per niche: which hooks won, fed back into script prompts
