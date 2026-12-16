# Outreel Agent

The outreach pipeline. **Planned: nothing here runs yet.** The package (`outreel_agent`) is an empty placeholder in the workspace; it has no command line and no features today. The design is in [meta/02-architecture/agent-pipeline.md](../../meta/02-architecture/agent-pipeline.md) and the requirements are FR-A1…A10 in [meta/01-product/requirements.md](../../meta/01-product/requirements.md).

## How it will be built

- Every LLM step will call the gateway's one public method, `outreel_llm.LLM.generate(task, instructions=..., prompt=..., output_type=...)`, with a Pydantic model as `output_type` (for example a lead score with a reason, or a drafted intro), so each reply arrives validated and typed. Which model serves each task stays in `config/llm.toml`.
- The command line will be a [Typer](https://typer.tiangolo.com/) app, following the same conventions as `outreel-studio` ([CLI conventions](../../meta/03-design/cli.md)).
- Videos are rendered by calling `outreel_studio`; the agent never talks to an LLM provider directly.

## Planned pipeline

| Step | How | LLM task in `config/llm.toml` |
|---|---|---|
| 1. Lead sources | CSV import, exports from analytics tools, search APIs. No scraping of sites whose terms forbid it. | none |
| 2. Enrich | Fetch the lead's public website, extract products, photos and contact | none |
| 3. Filter | Hard rules: niche, has contact, not contacted before | none |
| 4. Score | Rank leads and pick the product to demo | `lead_score` |
| 5. Demo | Script + render with Outreel Studio | `video_script` |
| 6. Draft intro | Fixed template plus 2-3 personalised sentences | `outreach_message` |
| 7. Review and send | A human approves each message. Email goes out rate-limited, with a working unsubscribe link (CAN-SPAM). Social DMs are copied by hand, never sent by a bot. | none |
| 8. Replies | Sort replies (interested, pricing question, not now, unsubscribe) and draft answers | `reply_triage` |

## Cost rules

- Code does the scraping, filtering, rendering and sending; the LLM only reads short, pre-trimmed text.
- No free-roaming browsing loops.
- Stable instructions go first in every prompt so provider-side prompt caching applies.
- Every call is written to the cost ledger: `uv run outreel-llm usage`.
