# ADR-0005: Structured JSON output with graceful degradation

- **Status:** accepted; mechanics superseded by [ADR-0008](0008-pydantic-ai-gateway.md) (per-model output modes and a corrective retry stand; parsing and validation now by Pydantic AI and Pydantic)
- **Date:** 2026-12-16

## Context

Scripts, scores and triage results are read by code. Providers differ: Anthropic supports JSON Schema output; some OpenAI-compatible providers support strict JSON Schema, others only "JSON mode", others neither.

## Decision

Per model, `json = "schema" | "object" | "prompt"`:

- `schema`: send the JSON Schema as a structured-output format.
- `object`: request JSON mode and append the schema to the system prompt.
- `prompt`: schema in the prompt only.

Every reply is then parsed (code fences stripped, outer object extracted), the required top-level keys and their types are checked, and on failure the model is re-asked once with the error. Callers validate deeper rules (e.g. `Script.validate()` checks image indexes).

## Alternatives considered

| Option | Why not |
|---|---|
| Require strict schema support | Excludes cheap providers that only offer JSON mode |
| Full JSON Schema validation library | Extra dependency; top-level check + domain validation covers current needs |
| Tool/function calling to force structure | Not uniformly supported; forced tool choice is rejected by some current models |

## Consequences

- Works across providers; the weakest mode costs at most one retry.
- Nested-shape errors are caught by domain validation, not the gateway.
