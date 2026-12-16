# Agent pipeline (`apps/agent`): design

Status: designed, not implemented. Requirements FR-A1…A10.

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
| Import | CSV / export parsers → lead store | — | — |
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

SQLite file under `data/` (planned): leads, state transitions with timestamps, demo paths, message drafts, approvals, send results, replies, unsubscribe list. Every state change is append-only so the history of each lead is auditable.

## Guardrails

- Unsubscribed or rejected leads are never contacted again.
- Daily send cap and per-domain spacing.
- Only public business contact data is stored.
- Social platforms: drafts only, the operator sends by hand.
