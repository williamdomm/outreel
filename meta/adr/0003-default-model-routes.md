# ADR-0003: DeepSeek V4.1 Flash via OpenRouter as the default, Claude as fallback

- **Status:** accepted
- **Date:** 2026-12-16

## Context

The agent is meant to run daily at volume, so per-call price dominates operating cost. The operator judged DeepSeek V4.1 Flash to give the best quality for its price for the writing and classification tasks Outreel needs. In December 2026 OpenRouter listed it at about $0.30 / $1.20 per million input / output tokens with very cheap cache reads; DeepSeek's own API was cheaper off-peak but has had capacity problems and abrupt price changes.

## Decision

Every route starts with `deepseek-flash` (OpenRouter), then `deepseek-direct` (DeepSeek API), then a Claude model sized to the task: Opus 5.5 for writing (`video_script`, `outreach_message`), Haiku 5.5 for classification (`lead_score`, `reply_triage`), Sonnet 5.5 for `default`. OpenRouter requests ask for providers that do not collect prompts for training.

## Alternatives considered

| Option | Why not (as default) |
|---|---|
| Claude for everything | Higher cost at volume; remains available by reordering routes |
| DeepSeek API only | Single point of failure; peak-hour pricing; data handled in one jurisdiction |
| Smallest/cheapest models everywhere | Outreach copy quality decides reply rates; saving fractions of a cent there is false economy |

## Consequences

- Expected LLM cost per lead well under a cent at current prices.
- Quality must be checked side by side on real inputs before changing defaults.
- The DeepSeek direct model id must be checked against DeepSeek's docs; it changes between releases.
