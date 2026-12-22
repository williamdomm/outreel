# ADR-0006: Humans approve content and outreach; no re-uploads, no bot DMs

- **Status:** accepted
- **Date:** 2026-12-16

## Context

Short-video platforms penalise unoriginal and re-uploaded content and ban automated messaging. Commerce platforms punish misleading product claims. Cold email to the US must meet CAN-SPAM (real sender, working opt-out). Generic AI outreach is ignored, and a burned domain or banned account destroys the sales channel.

## Decision

- The studio only uses assets the operator or client provides; there is no feature to download or repackage third-party videos.
- Script prompts forbid facts not in the brief; every script is saved for **human review** before rendering (`make` is the explicit opt-out).
- Every outreach message passes a **review queue**; email goes out rate-limited with a working unsubscribe; social DMs are drafted only, and sent by hand.
- Unsubscribed or rejected leads are never contacted again.

## Alternatives considered

| Option | Why not |
|---|---|
| Fully autonomous outreach | Account bans, spam-law exposure, wrong commitments to clients; reply rates of mass AI outreach are low |
| Re-upload tooling ("light edits to avoid detection") | Copyright infringement; platforms detect it; not something this project will build |

## Consequences

- The operator spends a little time each day approving; in exchange the channel stays healthy.
- Automation can expand later (e.g. auto-answering FAQs) once approval data shows it is safe.

### Amendment (2026-12-22): demos from a lead's own public photos

`outreel-agent demo` uses product photos and facts from the lead's own public website, which the lead has not provided. This is the one exception to "assets the operator or client provides", under these limits: `robots.txt` is honoured; the video is a sample of that lead's own product, for that lead only, never published or shown to others; a person reviews the script and photos before it is rendered and the message before it goes out. Once the lead is a client, videos are made from assets it provides. The operator remains responsible for whether using the photos this way is allowed.
