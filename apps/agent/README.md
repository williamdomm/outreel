# Outreel Agent

The outreach pipeline. **Early: only the lead store and CSV import run today.** Leads are imported from a CSV file into a SQLite lead store with an append-only state history; listing and inspecting them works from the command line. Enrichment, filtering, scoring, demos, drafting, review, sending and reply triage are not built yet. The design is in [meta/02-architecture/agent-pipeline.md](../../meta/02-architecture/agent-pipeline.md) and the requirements are FR-A1…A10 in [meta/01-product/requirements.md](../../meta/01-product/requirements.md).

## Lead store and CSV import

```bash
uv run outreel-agent leads import leads.csv        # prints e.g. "Imported 12, duplicates 3, invalid 1."
uv run outreel-agent leads list                    # table of every lead
uv run outreel-agent leads list --state new        # only leads in one state
uv run outreel-agent leads show 3                  # one lead and its full state history
uv run outreel-agent --db other.db leads list      # another store (or set OUTREEL_AGENT_DB)
```

- **CSV format:** a header row with `name` and `website`; `email` and `niche` are optional. Header names ignore case and spaces; a UTF-8 byte order mark (Excel) is fine. Other columns are not stored (a warning names them).
- **Public business contact data only.** The store keeps a business name, its website, an optional business email and an optional niche, nothing else. Import only contact details the business publishes itself.
- **Duplicates** are found by the website's domain (`https://www.Shop.example/about` = `shop.example`), against the store and earlier rows of the same file. **Invalid** rows (no name, a website without a domain name, a malformed email) are skipped; each skipped row is logged with its line number. Valid rows are added in one transaction.
- **Store:** `data/agent.db` in the working directory by default (`--db` or `OUTREEL_AGENT_DB` to change), SQLite through the SQLAlchemy ORM ([ADR-0010](../../meta/adr/0010-sqlite-sqlalchemy-lead-store.md)). Every lead starts in `new`; each state change is appended to its history and never edited or deleted.
- **Exit codes:** `0` success (also when some rows were skipped); `1` a CSV that cannot be read, is not UTF-8 or not valid CSV, or lacks a required column (nothing is imported), or `leads show` with an unknown id; `2` usage errors, such as an unknown `--state`.

Modules: `leads` (states, allowed transitions, domain normalisation, `LeadInput`), `store` (`LeadStore`), `importer` (`import_csv`), `settings` (`AgentSettings`), `cli`.

Tests live in `apps/agent/tests/` and use a SQLite file in a temporary folder; no network. From the repository root: `uv run pytest apps/agent/tests`.

## How it will be built

- Every LLM step will call the gateway's one public method, `outreel_llm.LLM.generate(task, instructions=..., prompt=..., output_type=...)`, with a Pydantic model as `output_type` (for example a lead score with a reason, or a drafted intro), so each reply arrives validated and typed. Which model serves each task stays in `config/llm.toml`.
- The command line is a [Typer](https://typer.tiangolo.com/) app, following the same conventions as `outreel-studio` ([CLI conventions](../../meta/03-design/cli.md)).
- Videos are rendered by calling `outreel_studio`; the agent never talks to an LLM provider directly.

## Planned pipeline

| Step | How | LLM task in `config/llm.toml` |
|---|---|---|
| 1. Lead sources | CSV import (done), exports from analytics tools, search APIs. No scraping of sites whose terms forbid it. | none |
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
