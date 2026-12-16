# Requirements

Status: ✅ done · 🚧 in progress · ⏳ planned. Priority: **M** must · **S** should · **C** could.

## Functional requirements

### Studio (video generation)

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-S1 | Accept a product brief (`product.json`: name, description, features, price, offer, audience, tone, language, target length, images) | M | ✅ |
| FR-S2 | Generate a script: a hook scene first, benefit scenes using only facts from the brief, a CTA scene last | M | ✅ |
| FR-S3 | Save the script as editable JSON and render only from that file, so a person can review it | M | ✅ |
| FR-S4 | Voiceover from the script, with per-word timings | M | ✅ |
| FR-S5 | Word-by-word subtitles with the current word highlighted; optional headline per scene | M | ✅ |
| FR-S6 | Turn each product photo into a motion clip without cropping the product | M | ✅ |
| FR-S7 | Output 1080×1920 H.264/AAC MP4 plus a caption-and-hashtags text file | M | ✅ |
| FR-S8 | Optional background music, ducked under the voice and faded out | S | ✅ |
| FR-S9 | Hook variants: N videos for one product, each with a different hook | S | ⏳ |
| FR-S10 | Build the brief from a product URL or pasted description | S | ⏳ |
| FR-S11 | Use client footage (video clips), not only stills | C | ⏳ |
| FR-S12 | Other aspect ratios (1:1, 16:9) | C | ⏳ |

### LLM gateway

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-L1 | One call interface for all tasks, independent of provider | M | ✅ |
| FR-L2 | Providers, models and keys set in a config file; no code change to switch | M | ✅ |
| FR-L3 | Per-task route: ordered list of models; skip models without a key; fall back on failure | M | ✅ |
| FR-L4 | Structured JSON output with shape checks and one corrective retry | M | ✅ |
| FR-L5 | Ledger of tokens, cost, latency per call; summaries by task, model, provider | M | ✅ |
| FR-L6 | Prefer the provider-reported charge (e.g. OpenRouter) over estimated cost | S | ✅ |
| FR-L7 | Batch mode for non-urgent bulk work at discounted rates | C | ⏳ |
| FR-L8 | Spending cap per day / per task | S | ⏳ |

### Agent (outreach)

| ID | Requirement | Priority | Status |
|---|---|---|---|
| FR-A1 | Import leads from CSV and exports of analytics tools | M | ⏳ |
| FR-A2 | Enrich a lead from its public website: products, images, public contact | M | ⏳ |
| FR-A3 | Rule-based filter: niche, has contact, not contacted before, not unsubscribed | M | ⏳ |
| FR-A4 | Score leads and pick the product to demo (LLM, `lead_score`) | S | ⏳ |
| FR-A5 | Render a personalised demo with the studio | M | ⏳ |
| FR-A6 | Draft an intro from a fixed template plus a few personalised sentences (`outreach_message`) | M | ⏳ |
| FR-A7 | Review queue: approve, edit or reject each message before sending | M | ⏳ |
| FR-A8 | Send approved emails with rate limits, a real sender and a working unsubscribe link | M | ⏳ |
| FR-A9 | Track every lead's state (new → demoed → contacted → replied → won/lost/unsubscribed) | M | ⏳ |
| FR-A10 | Sort replies and draft answers (`reply_triage`); escalate buying signals to the operator | S | ⏳ |

## Non-functional requirements

| ID | Requirement | Measure |
|---|---|---|
| NFR-1 Cost | LLM cost per lead through the full pipeline | ≤ $0.01 at default routes |
| NFR-2 Performance | Render time for a 30 s video on an Apple-silicon laptop | ≤ 60 s |
| NFR-3 Portability | Runs without GPU or a system ffmpeg install | `uv sync` is the only setup |
| NFR-4 Resilience | One provider down must not stop a task | Automatic fallback along the route |
| NFR-5 Vendor independence | Changing provider or model | Config edit only |
| NFR-6 Privacy | Prompts sent only to providers the operator configured; OpenRouter set to providers that do not train on prompts; keys only in `.env` | Reviewed in config |
| NFR-7 Compliance | No re-upload of third-party video; no automated social DMs; email meets CAN-SPAM; AI-content labels where required | Enforced by design ([ADR-0006](../adr/0006-human-in-the-loop-and-compliance.md)) |
| NFR-8 Observability | Every LLM call traceable to task, model and cost | Ledger + `outreel-llm usage` |
| NFR-9 Testability | Core logic testable without network or keys | Fake providers in tests |
