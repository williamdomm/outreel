# Outreel Agent

The outreach pipeline. Work in progress: nothing here runs yet.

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
