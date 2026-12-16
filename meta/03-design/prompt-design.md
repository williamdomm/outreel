# Prompt design

Rules that every prompt in Outreel follows. They serve three goals: truthful output, predictable structure, low cost.

## Rules

1. **Stable first, variable last.** System prompt and fixed instructions come first and never change between calls; the brief or lead data comes last. Providers cache identical prefixes, and cached input costs a small fraction of fresh input.
2. **Ground everything in the input.** Prompts say explicitly: use only facts in the brief; never invent specs, prices, reviews, certifications or results.
3. **Structured output.** Every machine-read reply is a Pydantic model passed as `output_type` to `LLM.generate`; the model's JSON Schema is what the LLM fills, and Pydantic validates the reply (one corrective retry on errors). How the schema reaches the model is set per model in `config/llm.toml`: `output = "native"` (provider JSON Schema mode), `"tool"` (forced tool call) or `"prompted"` (schema in the prompt, any model). See [ADR-0008](../adr/0008-pydantic-ai-gateway.md) (which superseded the mechanics of [ADR-0005](../adr/0005-json-output-strategy.md)). Free text only where a person reads it directly.
4. **Short inputs.** Code trims inputs first: a lead becomes a ~1–2k-token summary, never a raw web page.
5. **Write for the ear** (video scripts): plain words, short sentences, no emojis, hashtags or URLs in spoken text.
6. **One job per call.** Scoring, script writing and message drafting are separate tasks with separate routes, so each can use the cheapest model that does it well.

## Current prompts

| Task | Where | Output |
|---|---|---|
| `video_script` | `apps/studio/src/outreel_studio/scriptgen.py` (`SYSTEM`, output model `ScriptDraft`) | `ScriptDraft`: title, scenes[text, image, headline], caption, hashtags |
| `lead_score` | planned | Pydantic model: score, reason, product to demo |
| `outreach_message` | planned | Pydantic model: subject, opening line, 2–3 personalised sentences |
| `reply_triage` | planned | Pydantic model: category, urgency, draft reply |

## Changing a prompt

Change it in code, run it on a handful of real briefs, compare against the previous version, and note what changed in the pull request. Model swaps follow the same rule: same inputs, side-by-side outputs.
