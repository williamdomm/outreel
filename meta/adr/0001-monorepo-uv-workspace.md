# ADR-0001: One repository, three Python packages in a uv workspace

- **Status:** accepted
- **Date:** 2026-12-16

## Context

The product has three parts (LLM gateway, video studio, outreach agent) that change together, share configuration and are maintained by one person. The agent uses the studio; both use the gateway.

## Decision

A single repository managed as a **uv workspace**: `packages/llm` (outreel-llm), `apps/studio` (outreel-studio), `apps/agent` (outreel-agent), with a virtual root project that installs all three. Dependency direction is `agent → studio → llm`. Python 3.11+ only.

## Alternatives considered

| Option | Why not |
|---|---|
| Separate repositories | Version juggling and cross-repo changes for a one-person project |
| One flat package | Blurs boundaries; the gateway could not be reused or tested on its own |
| Mixed stack (e.g. TypeScript web + Python media) | Two toolchains before there is a web UI to justify it |

## Consequences

- `uv sync` sets up everything; one lockfile.
- Each package can later be published or split without restructuring.
- Boundaries are enforced by convention, not tooling; reviews must keep lower layers free of upward imports.
