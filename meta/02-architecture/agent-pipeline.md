# Agent pipeline (`apps/agent`): design

Status (0.6.0): implemented are the lead store and CSV import (FR-A1, FR-A9 store, history, to-do list and backup), website enrichment (FR-A2), the lead rules (FR-A3), scoring (FR-A4), demos (FR-A5), intro drafting (FR-A6), the review queue (FR-A7), message files for sending by hand (part of FR-A8), recording what happened then (FR-A9) and sorting pasted replies (FR-A10). Not implemented: sending from outreel. Requirements FR-A1…A10.

## Shape: a pipeline, not a free-roaming agent

Each lead moves through fixed stages. Code decides the order; the LLM is called at four points with short inputs. This is what keeps the cost near a cent per lead and makes every step inspectable ([ADR-0002](../adr/0002-provider-agnostic-llm-gateway.md), [ADR-0006](../adr/0006-human-in-the-loop-and-compliance.md)).

```mermaid
stateDiagram-v2
    [*] --> new: import
    new --> drafted: draft intro (first slice, by hand)
    new --> enriched: fetch public site
    new --> skipped: page refused, missing or not HTML
    enriched --> qualified: rules pass
    enriched --> skipped: rules fail
    skipped --> new: leads reopen (by hand)
    skipped --> enriched: leads reopen (by hand)
    qualified --> demoed: score + review script + render demo
    demoed --> drafted: draft intro
    drafted --> approved: operator approves/edits
    drafted --> rejected: operator rejects
    approved --> sent: email (rate-limited) or manual DM
    approved --> unsubscribed: suppressed before sending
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
| Import | CSV parser → lead store (implemented: `outreel_agent.importer`); headers of other exports are mapped with `--map` | — | — |
| Enrich | HTTP fetch, HTML parsing, product and image extraction, public contact (implemented: `outreel_agent.enrich`, `outreel-agent enrich`) | — | — |
| Filter | Rules: niche, contact present, not seen before, not unsubscribed (implemented: `outreel_agent.qualify`, `outreel-agent qualify`, and the suppression list, `outreel-agent unsubscribe`) | — | — |
| Score | Rank and choose the product to demo (implemented: `outreel_agent.score`, `outreel-agent score`) | `lead_score` | ~1–2k tokens |
| Demo | `outreel_studio` with a brief built from the chosen product, reviewed before rendering (implemented: `outreel_agent.demo`, `outreel-agent demo`) | `video_script` | ~1.5k tokens |
| Draft | Fixed template + 2–3 personalised sentences (implemented: `outreel_agent.drafts`, `outreel-agent draft`) | `outreach_message` | ~0.3–1k tokens |
| Review | Queue the operator works through (implemented on the CLI: `review`, `approve`, `reject`, `edit`; web later) | — | — |
| Send | By hand from the operator's mail client, with the files of `outreel-agent export` (implemented: `outreel_agent.outbox`); DMs copied by hand. Rate-limited sending from outreel is planned | — | — |
| Triage | Classify pasted replies, draft answers, escalate buying signals (implemented: `outreel_agent.triage`, `outreel-agent triage`) | `reply_triage` | ~1k tokens |

Each LLM stage is one call to `outreel_llm.LLM.generate(task, instructions=..., prompt=..., output_type=...)` with a Pydantic model as `output_type` (for example a score with a reason and the product to demo), so the stage receives a validated object; routes, fallbacks and cost recording stay in the gateway ([LLM gateway](llm-gateway.md)).

## Lead store

Implemented in `outreel_agent.store` ([ADR-0010](../adr/0010-sqlite-sqlalchemy-lead-store.md)): a SQLite file, `data/agent.db` relative to the working directory by default (`--db PATH` on `outreel-agent`, or `OUTREEL_AGENT_DB`), read and written through the SQLAlchemy 2 ORM with typed `Mapped[...]` columns. The file and its folder are created on first use.

| Table | Columns | Rules |
|---|---|---|
| `leads` | `id`, `name`, `website` (as imported), `domain` (unique), `email`, `niche`, `state`, `created_at` (UTC) | Public business contact data only; CSV columns other than name, website, email and niche are not stored |
| `state_changes` | `id`, `lead_id`, `from_state` (empty for the first entry), `to_state`, `at` (UTC), `note` | Append-only: SQLite triggers abort every `UPDATE` and `DELETE`, so the history of each lead stays auditable |
| `drafts` | `id`, `lead_id`, `subject`, `body`, `demo_path`, `status` (`pending`, `approved`, `rejected`), `reason`, `created_at`, `updated_at` (UTC) | Only `pending` drafts can be edited, approved or rejected; approving or rejecting changes the draft and moves its lead in one transaction |
| `enrichments` | `lead_id`, `url`, `title`, `description`, `text`, `products` (JSON), `image_urls` (JSON), `email`, `fetched_at` (UTC) | One row per enriched lead, written in the transaction that moves it to `enriched` |
| `scores` | `lead_id`, `score`, `reason`, `product`, `scored_at` (UTC) | Latest score per lead; scoring again replaces it |
| `demos` | `lead_id`, `product`, `video_path`, `rendered_at` (UTC) | One row per lead, written in the transaction that moves it to `demoed`; rendering again replaces it |
| `suppressions` | `id`, `kind` (`email`, `domain`), `value` (unique), `reason`, `created_at` (UTC) | Never contacted: an email address is stored lower-cased with its domain in ASCII form, a domain normalised like a lead website; adding a value that is already there keeps the first entry |

`state`, `from_state` and `to_state` hold the state names of the diagram above (`new`, `enriched`, `skipped`, `qualified`, `demoed`, `drafted`, `approved`, `rejected`, `sent`, `replied`, `won`, `lost`, `unsubscribed`), checked by a CHECK constraint. `LeadStore.transition` only allows the moves the diagram shows (`outreel_agent.leads.TRANSITIONS`) and writes the new current state and its history row in one transaction. Imported leads start in `new` with a history entry `imported from <file>`.

**Corrections by hand.** `LeadStore.set_email` (`leads set-email`) changes the address until the message is sent; its history row keeps the state and names the old and new address. After sending the address is fixed, so an opt-out from it still finds the lead. `LeadStore.reopen` (`leads reopen --reason`) is the only way out of `skipped`: the lead returns to the state it was skipped from and `qualify` applies its rules again. Both refuse a suppressed lead, `set_email` with either address, so neither gets around an opt-out. Past `qualify`, `set_email` also refuses the address of another lead that was chosen for outreach, contacted or rejected (`AddressInUseError`), as the rules do not run again.

Leads are identified by their website's domain: scheme, `www.`, port, path, query and letter case are dropped and international names converted to their ASCII form (IDNA 2008, so `straße.example` is not `strasse.example`; leads stored by 0.5.0 or older are corrected when the store is opened), so `https://www.Shop.example/about` and `shop.example` are the same lead. A website that is an IP address, a single label such as `localhost`, not `http`/`https`, or contains a user name or password is invalid. Optional emails are checked with `email-validator` (syntax only, no DNS lookup).

**Locking.** Every store transaction, reads included, starts with `BEGIN IMMEDIATE` (SQLAlchemy's pysqlite recipe: the `sqlite3` driver's own `BEGIN` is turned off on connect and the `begin` event emits the statement), so it holds SQLite's write lock from its first read to its commit. Two `outreel-agent` commands on one file take turns: the second waits up to 10 seconds (`BUSY_TIMEOUT`, the driver's busy timeout) and then sees what the first committed, so an `approve` and a `reject` of the same draft decide it once and the other fails with `not pending`. A wait that times out raises `StoreBusyError`; a domain another command added between the duplicate check and the insert raises `DuplicateLeadError` (also when only the unique index catches it).

**Suppression list (FR-A3, unsubscribed part).** `LeadStore.suppress(value, reason)` stores a value with `@` as an email address (lower-cased, its domain in ASCII form, so `info@bücher.example` and `info@xn--bcher-kva.example` are one entry) and anything else as a domain (`normalise_domain`, so `https://www.Shop.example/` is `shop.example`). A lead is suppressed when its email address is on the list, or when its website domain or its email's domain is a listed domain or a subdomain of one (`is_suppressed`; listing `acme.example` also covers `shop.acme.example` and `a@mail.acme.example`, while listing `shop.acme.example` does not cover `acme.example`). `add_draft` and `approve_draft` raise `SuppressedLeadError` for a suppressed lead inside their transaction, so a draft cannot be written or approved for it; rejecting is still allowed. `import_csv` skips suppressed rows and reports them. `LeadStore.unsubscribe` adds the entry and, in the same transaction, moves every matching lead in `approved` (an approved draft not sent yet, which so leaves the send queue), `sent` or `replied` to `unsubscribed` with the history note `unsubscribed: <value> (<reason>)`; matching leads in other states keep their state (the CLI logs each one). On the CLI: `outreel-agent unsubscribe <email|domain> [--reason TEXT]` and `outreel-agent suppressions list`. Nothing is sent.

The text of replies is not stored.

**Upgrades.** New data goes into new tables. Opening a store creates the tables it lacks, so a file from 0.4.0 keeps working without a migration (tested with a dump of a 0.4.0 store).

**Backups.** `outreel-agent backup <file>` (`outreel_agent.backup`) copies the store with SQLite's online backup API in one step, so the copy is one committed state even while another command writes. The copy goes to a temporary file, must pass `PRAGMA integrity_check` and then replaces the target. The live store is opened without the upgrade above, so it can be backed up before a new version touches it.

## Enrichment (FR-A2)

`outreel-agent enrich <id>` or `--all-new` reads one page per `new` lead, the website it was imported with (`https` first, then `http`, when no scheme was given), with no LLM call:

1. A suppressed lead is skipped without a request.
2. The page is fetched with `outreel_studio.webpage` (public addresses only, size limits, no cookies). `outreel_studio.robots` checks every request, redirects included, against the host's `robots.txt` as in RFC 9309 (longest match, wildcards; no file means allowed, an unreadable one means not now).
3. Stored are the title, meta description, the first 4,000 characters of text, JSON-LD products (name, description, brand, price, photos), photo URLs and a business mailbox. Control characters and email addresses are removed from the title, the texts and the product fields. Only a role mailbox at the lead's domain, or a mailbox that is the business name (alone or with a word such as `shop`, `official` or a role), is kept; other addresses may be a person's. The mailbox becomes the lead's email if it had none.
4. The lead moves to `enriched`, or to `skipped` with the reason. A `skipped` lead only comes back by hand (`leads reopen`), so a site that cannot be reached now (DNS, connection, timeout, HTTP 429 or 5xx) leaves the lead `new`: being offline must not discard a list. `--skip-unreachable` skips those too.

## Lead rules (FR-A3)

`outreel-agent qualify` checks every `enriched` lead, oldest first, and moves it to `qualified`, or to `skipped` with every broken rule in the history note:

- the niche is allowed (`--niche`, else `OUTREEL_ALLOWED_NICHES`, ignoring letter case); with no list any lead passes, with a list a lead without a niche does not;
- it has an email address;
- it is not suppressed;
- no other lead with the same email address, or whose domain is a parent or sub domain, is in a state other than `new`, `enriched` or `skipped`. So a business that was contacted, rejected or is already being worked on is not picked twice, also within one run.

The rules are read and the moves written in one transaction. `--dry-run` prints the same decisions and changes nothing.

## Scoring (FR-A4)

`outreel-agent score <id>` or `--all` makes one `lead_score` call per `qualified` lead. The prompt holds the stored name, website, niche, title, description, products and up to 2,500 characters of page text; the email address is not sent. The result is a score from 0 to 100, a one-sentence reason and the product to demo. Code checks that the product is one of the stored products, or, when the site has no structured product data, that its name occurs in the stored text (it may then be empty). The reason is only instructed to stay with the data, so read it as an opinion. Scoring does not move the lead, and suppressed leads are not scored.

## Demos (FR-A5)

A demo is a **sample for that lead only**: it shows the lead's own product and photos, stays in a local folder and is not published or shown to anyone else ([ADR-0006](../adr/0006-human-in-the-loop-and-compliance.md), amendment). It takes two commands with a person in between:

1. `outreel-agent demo <id>` works on a `qualified`, not suppressed lead. Code builds `product.json` from the stored data: the product `score` picked (or `--product`, which must also be named on the site), its description and its price. When the site has no description of the product, the brief says only who sells it and what the shop's page says about itself. Up to 6 photos are downloaded, the product's own or else the page's (with a warning, since those may show something else). The `video_script` route writes `script.json`. All files go to `demos/<domain>/` next to the lead store, and the command stops.
2. The operator checks both files, in particular the photos and the price (it may have changed since the site was read), and edits them.
3. `outreel-agent demo <id> --render` renders `video.mp4` with subtitles and a cover, records it in `demos` and moves the lead to `demoed`.

Without usable photos the brief is still written: add photos to the folder, list them under `images` and run the first command again. It then uses the edited brief. An existing script is replaced only with `--force`.

## Drafting and review (FR-A6, FR-A7)

`outreel-agent draft <lead-id> [--demo video.mp4]` works on a lead in `new` or `demoed`. Leads normally arrive as `demoed`, and the video from `demo --render` is attached unless `--demo` names another (a missing file is an error). `new → drafted` lets the operator draft for a lead picked by hand and attach a demo rendered by hand with `outreel-studio`.

1. The sender must be set before any paid call: `OUTREEL_SENDER_NAME` and `OUTREEL_SENDER_ADDRESS` (a postal address on one line, which CAN-SPAM asks for), from the environment or `.env`.
2. One `LLM.generate("outreach_message", ..., output_type=IntroDraft)` call gets a subject (one line), an opening line and 2–3 sentences. The prompt holds the lead's name, website and niche, whether a demo is attached and, for an enriched lead, up to 500 characters of the page description and up to 8 products (name and 200 characters of description). Prices are left out because they may have changed; email addresses and the demo path are not sent. The instructions forbid invented facts, numbers or offers and tell the model to treat the fenced data as data; website text cannot close the fence (`outreel_agent.leads.fence`, shared with scoring and triage).
3. The parts are rendered into `outreel_agent/templates/intro_email.txt.j2` (Jinja2, plain text, `StrictUndefined`), which adds the demo sentence when a demo is attached, a fixed call to reply, the signature, a real-sender line `Sent by <name>, <address>.` and `To stop getting emails from me: %UNSUBSCRIBE_URL%`. `export` replaces the placeholder.
4. The draft is saved as `pending` and the lead moves to `drafted` (history note `draft N written`).

The operator then works through `outreel-agent review`, which prints every pending draft in full, and decides with `approve <id>` (lead → `approved`), `reject <id> [--reason TEXT]` (lead → `rejected`, never contacted) or `edit <id>`, which opens `Subject:` plus the body in `$VISUAL`/`$EDITOR` (via `click.edit`) and saves only if the subject is set and the `Sent by` line and `%UNSUBSCRIBE_URL%` are still there. Every state change is logged at INFO and appended to the lead's history; edits keep the lead in `drafted` and are logged. Nothing is sent by these commands.

## Message files (FR-A8, partial)

`outreel-agent export <folder>` writes each approved draft whose lead is still `approved` as an `.eml` file, built with the standard library's `email` package. Outreel sends nothing: the operator opens a file, sends it and stays the last check.

- **Sender.** `From` is `OUTREEL_SENDER_NAME` and `OUTREEL_SENDER_EMAIL`. A draft that names another sender or postal address than the settings is refused.
- **Opt-out.** `%UNSUBSCRIBE_URL%` becomes `reply "unsubscribe" or write to <sender email>`, and `List-Unsubscribe` holds a `mailto:` URL. There is no web link, so the operator must watch that mailbox and run `unsubscribe`. A mail client may drop the header when it sends the file; the line in the body stays.
- **Suppression.** Checked again when exporting. A file written earlier whose lead has since been suppressed or left `approved` is named, with a request to delete it.
- **Corrected address.** A file already written for another address of the lead is kept but named, with a request not to send it; `--force` writes it again.
- **Header injection.** A line break or control character in a subject, name, address or attachment name refuses the message. The `To` header holds the address only.
- **Opening a file.** `X-Unsent: 1` asks clients that know it (Outlook) to open the file as a draft; others may show it as a received message, to be resent or copied.

## After sending (FR-A9)

The operator records what happened: `mark-sent <lead-id>` after sending, `mark-replied`, then `won` or `lost`. Each is one `LeadStore` transition with an optional note, so a move the diagram does not show is refused with the possible ones.

**Daily cap.** `OUTREEL_DAILY_SEND_CAP` (default 20, 0 pauses) counts the leads that entered `sent` since midnight UTC, from `state_changes`. `mark-sent` checks it in its own transaction and refuses beyond it. `export` writes at most what is left today, oldest first; messages exported earlier but not marked yet count, so running it again does not add more. The cap only works if sent messages are marked.

## Reply triage (FR-A10)

`outreel-agent triage <lead-id> <file or ->` sorts a reply that the operator pasted; outreel does not read a mailbox. The reply is untrusted text:

1. Lines quoted with `>` and the opt-out line of our own message are dropped, so quoting it is not an opt-out.
2. Code looks for an explicit English opt-out ("unsubscribe", "remove us from your list", "stop emailing us", a line that only says "stop"). A match suppresses the lead's email address (or its domain when it has none) and moves the lead to `unsubscribed`. No model or key is involved, so nothing in the reply can talk it out of that. It errs on the side of suppressing, and there is no command that removes an entry.
3. Otherwise one `reply_triage` call gets the business name and up to 4,000 characters, without email addresses, fenced as data. It returns a category, a one-line summary and an answer; an answer with a link, an email address or control characters is refused. Prices and dates are to be placeholders such as `[price]`, which is instructed, not checked.
4. A `sent` lead moves to `replied`. When only the model reads an opt-out (other wording or language), the operator gets the `unsubscribe` command to run instead of an answer.

The operator checks, edits and sends every answer by hand. The reply and the answer are not stored; the history note keeps the category of the first one.

## To-do list

`outreel-agent todo` (`outreel_agent.todo`) derives the operator's next step for each lead from its state, its pending draft, the demo files and the suppression list, and prints the commands for it. It writes nothing. A suppressed lead is listed only when it must still be stopped (`reject` its draft, or `unsubscribe` one that 0.4.0 left in the queue). Leads that wait for a pipeline command such as `enrich` are not listed.

## Funnel numbers

`outreel-agent stats [--since DATE]` is computed from `state_changes` alone (`outreel_agent.stats`). Each row takes the leads that entered a state in the period and follows them to their next state, whenever that happened. A lead counts once per state, with its last entry when it was reopened. So a lead drafted straight from `new` distorts no row and no conversion is above 100 %, but recent leads that still wait lower it. The reply rate is the share of `sent` leads that moved to `replied`; an opt-out reply handled by `triage` moves `sent` to `unsubscribed` and counts as dropped, not as a reply.

**LLM cost per lead (NFR-1).** Every LLM call for a lead (`lead_score`, `video_script`, `outreach_message`, `reply_triage`) is recorded in the gateway's ledger with the reference `lead:<id>`, never a name or address. `leads show` sums it for one lead and `stats` over all leads with recorded calls, against the target of 0.01 USD (`outreel_agent.costs`). Not counted are failed calls, which the ledger does not hold, and calls recorded before references existed. A call older than the lead is ignored, as it came from an earlier store with the same id; two stores in use with one ledger do mix.

## Guardrails

- Unsubscribed or rejected leads are never contacted again.
- Daily send cap (implemented); per-domain spacing (planned).
- Only public business contact data is stored.
- Social platforms: drafts only, the operator sends by hand.
