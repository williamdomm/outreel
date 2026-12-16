# Users and market

## Who runs Outreel (operators)

| Persona | Situation | What they need from Outreel |
|---|---|---|
| **Solo freelancer** | Sells video or AI-automation services to overseas clients; works alone, often part-time | Produce fast, find clients without a sales team, keep API costs predictable |
| **Small creative agency** | 2–10 people serving e-commerce brands | Volume, hook variants for testing, consistent style, white-label output |
| **In-house marketer** | Runs content for one brand with many SKUs | One video per SKU, refreshed often, without an editor |

## Who the videos are for (operators' clients)

**Primary:** small and mid-size sellers on short-video commerce platforms, US market first.

- 10–200 products, already selling, but few videos per product (often fewer than 5, or only static images).
- Niches that demo well from photos and carry low claim risk: home and kitchen, gadgets, accessories.
- Avoid at first: cosmetics and supplements (health claims are sensitive and heavily policed).

**Secondary:** TikTok Shop and affiliate agencies that need dozens to hundreds of videos per month.

**Not targeted:** large brands (served by big agencies) and first-week sellers (no budget).

## Market facts that shaped the product

| Observation | Consequence for Outreel |
|---|---|
| Short-video commerce in the US is growing fast and video drives a large share of sales | Demand for product video is real and recurring |
| Platforms ship free one-click video generators | The generator alone is a commodity; differentiate on service, variants and outreach ([ADR-0007](../adr/0007-service-first-positioning.md)) |
| Platforms penalise unoriginal and mass-produced content, and re-uploads | Original videos only, built from the client's own assets ([ADR-0006](../adr/0006-human-in-the-loop-and-compliance.md)) |
| Human UGC costs about $100–300 per video | Room to price far below UGC while keeping high margins |
| Inboxes are flooded with generic AI outreach | Each first message must carry a demo made for that lead |
| LLM prices fall and shift monthly; providers have outages | Provider-agnostic gateway with fallbacks ([ADR-0002](../adr/0002-provider-agnostic-llm-gateway.md)) |

Figures above come from public industry reporting gathered in December 2026 and change quickly; re-check before relying on them.
