# Agent pipeline (`apps/agent`): design

Status: designed; the lead store and CSV import are implemented (FR-A1 CSV part, FR-A9 store and history), the other stages are not. Requirements FR-A1…A10.

## Shape: a pipeline, not a free-roaming agent

Each lead moves through fixed stages. Code decides the order; the LLM is called at four points with short inputs. This is what keeps the cost near a cent per lead and makes every step inspectable ([ADR-0002](../adr/0002-provider-agnostic-llm-gateway.md), [ADR-0006](../adr/0006-human-in-the-loop-and-compliance.md)).

```mermaid
stateDiagram-v2
    [*] --> new: import
    new --> enriched: fetch public site
    new --> skipped: no site / fetch failed
    enriched --> qualified: rules pass
    enriched --> skipped: rules fail
    qualified --> demoed: score + render demo
    demoed --> drafted: draft intro
    drafted --> approved: operator approves/edits
    drafted --> rejected: operator rejects
    approved --> sent: email (rate-limited) or manual DM
    sent --> replied
    sent --> lost: no reply after follow-ups
    replied --> won
    replied --> lost
    replied --> unsubscribed
    sent --> unsubscribed
```

## Stages

| Stage | Implementation | LLM task | Input size |
|---|---|---|---|
| Import | CSV parser → lead store (implemented: `outreel_agent.importer`); export parsers planned | — | — |
| Enrich | HTTP fetch, HTML parsing, product and image extraction, public contact | — | — |
| Filter | Rules: niche, contact present, not seen before, not unsubscribed | — | — |
| Score | Rank and choose the product to demo | `lead_score` | ~1–2k tokens |
| Demo | `outreel_studio` with a brief built from the chosen product | `video_script` | ~1.5k tokens |
| Draft | Fixed template + 2–3 personalised sentences | `outreach_message` | ~1.5k tokens |
| Review | Queue the operator works through (CLI first, web later) | — | — |
| Send | Email with rate limit, real sender, unsubscribe link; DMs copied by hand | — | — |
| Triage | Classify replies, draft answers, escalate buying signals | `reply_triage` | ~1k tokens |

Each LLM stage will be one call to `outreel_llm.LLM.generate(task, instructions=..., prompt=..., output_type=...)` with a Pydantic model as `output_type` (for example a score with a reason and the product to demo), so the stage receives a validated object; routes, fallbacks and cost recording stay in the gateway ([LLM gateway](llm-gateway.md)).

## Lead store

Implemented in `outreel_agent.store` ([ADR-0010](../adr/0010-sqlite-sqlalchemy-lead-store.md)): a SQLite file, `data/agent.db` relative to the working directory by default (`--db PATH` on `outreel-agent`, or `OUTREEL_AGENT_DB`), read and written through the SQLAlchemy 2 ORM with typed `Mapped[...]` columns. The file and its folder are created on first use.

| Table | Columns | Rules |
|---|---|---|
| `leads` | `id`, `name`, `website` (as imported), `domain` (unique), `email`, `niche`, `state`, `created_at` (UTC) | Public business contact data only; CSV columns other than name, website, email and niche are not stored |
| `state_changes` | `id`, `lead_id`, `from_state` (empty for the first entry), `to_state`, `at` (UTC), `note` | Append-only: SQLite triggers abort every `UPDATE` and `DELETE`, so the history of each lead stays auditable |

`state`, `from_state` and `to_state` hold the state names of the diagram above (`new`, `enriched`, `skipped`, `qualified`, `demoed`, `drafted`, `approved`, `rejected`, `sent`, `replied`, `won`, `lost`, `unsubscribed`), checked by a CHECK constraint. `LeadStore.transition` only allows the moves the diagram shows (`outreel_agent.leads.TRANSITIONS`) and writes the new current state and its history row in one transaction. Imported leads start in `new` with a history entry `imported from <file>`.

Leads are identified by their website's domain: scheme, `www.`, port, path, query and letter case are dropped and international names converted to IDNA, so `https://www.Shop.example/about` and `shop.example` are the same lead. A website that is an IP address, a single label such as `localhost`, not `http`/`https`, or contains a user name or password is invalid. Optional emails are checked with `email-validator` (syntax only, no DNS lookup).

Still planned in the store: demo paths, message drafts, approvals, send results, replies and the unsubscribe list.

## Guardrails

- Unsubscribed or rejected leads are never contacted again.
- Daily send cap and per-domain spacing.
- Only public business contact data is stored.
- Social platforms: drafts only, the operator sends by hand.
