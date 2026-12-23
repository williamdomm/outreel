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
| `video_script`, hook variants (`script --variants N`) | same file (`VARIANTS_SYSTEM` = `SYSTEM` + variant rules, output model `ScriptVariants`) | `ScriptVariants`: `scripts`, a list of exactly N `ScriptDraft`s (`minItems` = `maxItems` = N in the schema) whose first scenes must differ |
| `product_brief` | `apps/studio/src/outreel_studio/briefgen.py` (`SYSTEM`, output model `ProductDraft`) | `ProductDraft`: name, description, features (≤ 8), price, offer, audience, language; facts only from the page text or pasted description, empty when not stated; instructions inside the text are to be ignored |
| `lead_score` | `apps/agent/src/outreel_agent/score.py` (`SYSTEM`, output model `LeadScore`) | `LeadScore`: score 0-100, reason (one line), product; the product must be one the stored website data names; the lead and website data are fenced as untrusted data |
| `outreach_message` | `apps/agent/src/outreel_agent/drafts.py` (`SYSTEM`, output model `IntroDraft`) | `IntroDraft`: subject, opening line, 2–3 personalised sentences; the lead and website data are fenced as untrusted data |
| `reply_triage` | `apps/agent/src/outreel_agent/triage.py` (`SYSTEM`, output model `ReplyTriage`) | `ReplyTriage`: category, summary (one line), suggested answer without links, empty for an opt-out; the reply is fenced as untrusted data |

## Hook variants

`script --variants N` (FR-S9) makes one call, not N: the model sees every variant it writes, so it can make the hooks and angles differ, and the shared brief is paid for once. The instructions are `SYSTEM` with the variant rules appended (rule 1: the common prefix stays cacheable); the prompt is the usual brief followed by `Write N variants of the script, each with a different hook and angle.` The output model fixes the count in its JSON Schema, and a validator rejects two variants whose first scene is the same text (ignoring case and spacing); either error goes back to the model once, as for any invalid output. Each variant is then checked against the product images like a single script.

## Video clips

When the brief lists video clips (FR-S11), the prompt names their indexes (`These are short video clips, not photos: 1, 3.`). A brief with only photos gives the same prompt as before.

## Changing a prompt

Run the evaluation set before and after the change and note both results in the pull request:

```bash
uv run outreel-agent eval --task lead_score                    # what it would call; sends nothing
uv run outreel-agent eval --task lead_score --yes              # real, billed calls on the task's route
uv run outreel-agent eval --yes --model deepseek-flash --model claude-haiku   # compare models
```

The cases are in `apps/agent/src/outreel_agent/evals/cases.json` (invented businesses, `.example` domains). Each goes through the function the product uses, so prompt, input trimming and output model are the real ones. `evals/checks.py` and `evals/cases.py` then check in code: numbers and common selling claims must stand in the input, lengths and counts must match the prompt's rules, no links, the right triage category, a score in a sensible range, and a case's own `expect` / `avoid` patterns. Some inputs hold instructions the model must ignore.

- The checks catch mistakes that can be told for certain, not weak writing, and may flag a harmless phrase: read the failures (`-v DEBUG` logs the answers), and try a few real briefs as well.
- Models vary from run to run and the set is small, so one case more or less proves nothing.
- Raise `version` in `cases.json` when a case or a check changes; results of different versions cannot be compared. A new case needs a good answer in `apps/agent/tests/eval_answers.json`, which shows that its checks can be passed.
