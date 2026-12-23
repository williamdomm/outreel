# Outreel Agent

The outreach pipeline. **The lead store, CSV import, website enrichment, lead rules, scoring, sample videos, intro drafts, the review queue, message files for sending by hand, recorded outcomes, reply triage, the to-do list, funnel numbers, LLM cost per lead, store backups and the prompt evaluation set run today.** Leads are imported from a CSV file into a SQLite lead store with an append-only state history; listing and inspecting them works from the command line, and an intro can be drafted for a lead and approved, edited or rejected. Email addresses and domains that must never be contacted go on a suppression list. Outreel sends nothing itself: you send approved messages from your mail client, record the outcome and paste replies to have them sorted. The design is in [meta/02-architecture/agent-pipeline.md](../../meta/02-architecture/agent-pipeline.md) and the requirements are FR-A1…A10 in [meta/01-product/requirements.md](../../meta/01-product/requirements.md).

## Lead store and CSV import

```bash
uv run outreel-agent leads import leads.csv        # prints e.g. "Imported 12, duplicates 3, suppressed 0, invalid 1."
uv run outreel-agent leads import export.csv --map name="Shop name" --map website=URL   # other headers
uv run outreel-agent leads list                    # table of every lead
uv run outreel-agent leads list --state new        # only leads in one state
uv run outreel-agent leads list --sort score        # best score first
uv run outreel-agent leads show 3                  # one lead and its full state history
uv run outreel-agent leads set-email 3 info@shop.example         # set or correct the address by hand
uv run outreel-agent leads reopen 3 --reason "address found"     # skipped -> new or enriched again
uv run outreel-agent leads export leads-out.csv     # every lead with state and score, for a spreadsheet
uv run outreel-agent --db other.db leads list      # another store (or set OUTREEL_AGENT_DB)
uv run outreel-agent --version                     # prints e.g. "outreel-agent 0.6.0" and exits
```

- **CSV format:** a header row with `name` and `website`; `email` and `niche` are optional. Header names ignore case and spaces; a UTF-8 byte order mark (Excel) is fine. Cells may be separated by commas, semicolons or tabs (as Excel saves in locales with a decimal comma, or as tab-separated text); the delimiter is detected from the first 8 KB of the file, and commas are assumed when it cannot be told. Other columns are not stored (a warning names them).
- **Exports with other headers** (such as those of analytics tools): name the column of each field with `--map FIELD=HEADER`, for `name`, `website`, `email` or `niche`. A header the file does not have is an error that lists the ones it has. The file must be UTF-8 CSV with the headers in its first row.
- **Public business contact data only.** The store keeps a business name, its website, an optional business email and an optional niche, plus the website data described below. Import only contact details the business publishes itself.
- **Suppressed** rows (email address, website domain or email domain on the suppression list, see below) are skipped and counted.
- **Duplicates** are found by the website's domain (`https://www.Shop.example/about` = `shop.example`), against the store and earlier rows of the same file. **Invalid** rows (no name, a website without a domain name, a malformed email) are skipped; each skipped row is logged with its line number. Valid rows are added in one transaction.
- **Store:** `data/agent.db` in the working directory by default (`--db` or `OUTREEL_AGENT_DB` to change), SQLite through the SQLAlchemy ORM ([ADR-0010](../../meta/adr/0010-sqlite-sqlalchemy-lead-store.md)). Every lead starts in `new`; each state change is appended to its history and never edited or deleted. Commands on the same store take turns (each transaction takes SQLite's write lock with `BEGIN IMMEDIATE`); one that waits more than 10 seconds exits 1 with `The lead store <path> is busy: …`.
- **Corrections:** `set-email` works until the lead's message is sent. `reopen` takes back a `skipped` lead only; rejected, won, lost and unsubscribed leads stay as they are. Both are kept in the history and refused for a lead on the suppression list. Once a lead is qualified, `set-email` also refuses the address of another lead that was chosen, contacted or rejected.
- **Exit codes:** `0` success (also when some rows were skipped); `1` a CSV that cannot be read, is not UTF-8 or not valid CSV, or lacks a required or mapped column (nothing is imported), an import that loses a race with another command for one of its domains (nothing is imported; run it again), a busy store, or `leads show` with an unknown id; `2` usage errors, such as an unknown `--state`.

### Backups

```bash
uv run outreel-agent backup data/agent-2026-12-23.db   # the folder must exist; --force replaces a file
```

The copy is consistent also while other commands run, and is checked before it is kept. It holds the lead store only, not the `demos/` folder, and the same contact data as the store, so keep it as safe (`data/` is not tracked by git). To restore, copy it back to `data/agent.db` while no command runs. Opt-outs and sent messages recorded after the backup are then missing: add the opt-outs again with `unsubscribe` before you write to anyone.

## Website enrichment

```bash
uv run outreel-agent enrich 3            # one new lead
uv run outreel-agent enrich --all-new    # every new lead; ends with "Enriched 8, skipped 1, unreachable 1."
```

- **What it reads:** the one page the lead was imported with, through the same guarded fetcher as `outreel-studio brief`, and only if the site's `robots.txt` allows it. No LLM is called.
- **What it stores:** title, description, a text excerpt without email addresses, products from the page's structured data, photo URLs, and a business mailbox (`info@…` at the lead's domain or one named after the business; an address that looks like a person's is left out). The mailbox becomes the lead's email if it had none. `leads show` prints it.
- **States:** `new` → `enriched`, or `skipped` with the reason (undo with `leads reopen`). A site that cannot be reached now leaves the lead `new` and the command exits 1; run it again later, or add `--skip-unreachable`.

## Lead rules

```bash
uv run outreel-agent qualify --niche skincare --niche drinkware --dry-run   # only print the decisions
uv run outreel-agent qualify                                                # niches from OUTREEL_ALLOWED_NICHES, else any
```

Each `enriched` lead moves to `qualified`, or to `skipped` with every reason in its history (after a correction, `leads reopen` and qualify again). It needs an allowed niche (when a list is given), an email address, no entry on the suppression list, and no other lead of the same business (same address, or a parent or sub domain) that is being worked on, was contacted or was rejected.

## Scoring

```bash
uv run outreel-agent score 3        # one qualified lead (again); LLM task lead_score
uv run outreel-agent score --all    # every qualified lead without a score
```

The model sees only the stored lead and website data, not the email address, and returns a score from 0 to 100, a one-sentence reason and the product to demo, which must be one the site names. The lead stays `qualified`. A failed call stops the command with exit status 1; scores made before it are kept.

## Sample videos (demos)

A demo is a **sample for that lead only**. It shows the lead's own product and photos: do not publish it, reuse it or show it to anyone else ([ADR-0006](../../meta/adr/0006-human-in-the-loop-and-compliance.md)).

```bash
uv run outreel-agent demo 3                         # brief, photos and script; then it stops
uv run outreel-agent demo 3 --product "Trail Mug"   # another product named on the site
# review and edit data/demos/<domain>/product.json and script.json
uv run outreel-agent demo 3 --render                # video.mp4; lead -> demoed
```

- **Preparing** works on `qualified` leads. The brief is built from the stored website data without an LLM; only the script is written by one (task `video_script`). Files go to `demos/<domain>/` next to the lead store. An existing script is kept unless `--force`.
- **Review** the photos (when the site lists none for the product, the page's are used), the price and every claim in the script.
- **No usable photos?** The brief is still written: put photos in the folder, list them under `images` and run the command again.
- **Next:** `draft` attaches the rendered video by itself.

## Intro drafts and the review queue

```bash
export OUTREEL_SENDER_NAME="Your Studio"                 # or put both in .env
export OUTREEL_SENDER_ADDRESS="1 Example Street, Town, Country"
uv run outreel-agent draft 3                             # LLM task outreach_message; prints "Draft 1 for lead 3 (…): subject"
uv run outreel-agent draft 4 --demo out/acme/video.mp4   # another video than the one from `demo`
uv run outreel-agent review                              # every pending draft in full
uv run outreel-agent edit 1                              # opens $VISUAL / $EDITOR
uv run outreel-agent approve 1                           # lead -> approved (nothing is sent)
uv run outreel-agent reject 2 --reason "wrong niche"     # lead -> rejected, never contacted
```

- **What the LLM writes:** a subject, an opening line and 2-3 sentences, validated as a Pydantic model, from the lead's name, website and niche and, once enriched, its page description and products (a lead drafted straight from `new` has none, so its intro is more general). It is told not to invent facts, numbers or offers. The lead's email address and the demo's path are not sent to it.
- **What the template adds** (`src/outreel_agent/templates/intro_email.txt.j2`, Jinja2): the demo sentence when there is a demo (from `demo --render` or `--demo`), a fixed invitation to reply, the signature, a real-sender line `Sent by <name>, <address>.` and `To stop getting emails from me: %UNSUBSCRIBE_URL%`. `export` replaces the placeholder with how to opt out.
- **States:** `draft` works on leads in `demoed`, or in `new` for a lead picked by hand, and moves them to `drafted`. `approve` moves the lead to `approved`, `reject` to `rejected`; both are logged and appended to the lead's history (`leads show`). `edit` keeps the lead in `drafted`; it saves only when the `Subject:` line, the `Sent by` line and `%UNSUBSCRIBE_URL%` are still there. Only pending drafts can be changed.
- **Exit codes:** `1` for a missing sender, an unknown lead or draft, a lead in another state, a draft that is no longer pending, a failed LLM call, no editor, or an edit that lost a required line; `2` for usage errors such as a `--demo` file that does not exist.

## Sending by hand

```bash
export OUTREEL_SENDER_EMAIL="hello@studio.example"   # besides OUTREEL_SENDER_NAME and OUTREEL_SENDER_ADDRESS
uv run outreel-agent export data/outbox              # one .eml file per approved draft; nothing is sent
```

Open each file in your mail client, check it and send it. The file carries your sender line, the opt-out line, a `List-Unsubscribe` header and the demo video. Opt-outs arrive in your mailbox: answer each one with `unsubscribe`. Leads that are suppressed or have no email address are not exported, and files you should no longer send are listed as `Delete …`. Existing files are kept unless `--force`.

Then record what happened, so the history, the daily cap and later leads stay right:

```bash
uv run outreel-agent mark-sent 3                          # approved -> sent
uv run outreel-agent mark-replied 3 --note "wants a call"  # sent -> replied
uv run outreel-agent won 3                                # or: lost 3 (also from sent)
```

`OUTREEL_DAILY_SEND_CAP` (default 20) is the most leads you can mark as sent per UTC day; `export` writes no more messages than are left today. A move the pipeline does not allow exits 1 and lists the possible ones.

## Replies

```bash
uv run outreel-agent triage 3 reply.txt    # or paste into: outreel-agent triage 3 -   (end with Ctrl-D)
```

- **Opt-outs first:** an explicit English opt-out phrase puts the lead on the suppression list at once, without an LLM. There is no command to undo that. Do not answer it.
- **Otherwise** the LLM task `reply_triage` sorts the reply (interested, pricing question, not now, not interested, unsubscribe) and suggests an answer. Fill in placeholders such as `[price]`, check it and send it yourself. A `sent` lead moves to `replied`.
- **Privacy:** the reply goes to your LLM provider without email addresses, cut to 4,000 characters; names and signatures in it are not removed. It is not stored.

## What to do next

```bash
uv run outreel-agent todo                       # what waits for you, with the commands to run
uv run outreel-agent todo --follow-up-days 14   # list sent leads without a reply after 14 days (default 7)
```

It lists replies to answer, approved messages to send, drafts and demos to review, and sent leads without a reply. It changes nothing and contacts nobody. Where several commands are alternatives (`won` or `lost`), run the one that fits.

## Funnel numbers

```bash
uv run outreel-agent stats                      # every state, reply rate and win rate
uv run outreel-agent stats --since 2026-12-01   # leads that entered each state since that UTC day
```

Conversion is the share of the leads that entered a state and moved on to the next stage; leads still waiting count as not moved on. The numbers are only as good as what you record with `mark-sent`, `mark-replied` (or `triage`), `won` and `lost`. An opt-out counts as dropped, not as a reply.

`stats` and `leads show` also report the LLM cost per lead against the target of $0.01, from the calls in the cost ledger that name the lead (calls made before this was added do not). Lead stores that share one ledger mix their costs, because the ledger only knows `lead:<id>`.

`leads export` puts an apostrophe before a cell that a spreadsheet would run as a formula. The file can be imported again (such a name keeps its apostrophe); state and score are not imported.

## Prompt evaluation

```bash
uv run outreel-agent eval          # shows the calls it would make; sends nothing
uv run outreel-agent eval --yes    # real, billed calls: pass rate and cost per task and model
```

23 invented cases for scripts, scores, intros and reply triage, checked in code; `--task` and `--model ALIAS` (both repeatable) narrow it. The calls are in the cost ledger and stop at your `[limits]` caps; set one first, as there is none by default. It does not touch the lead store. How to read and extend it: [prompt design](../../meta/03-design/prompt-design.md#changing-a-prompt).

## Suppression list and unsubscribes

```bash
uv run outreel-agent unsubscribe info@shop.example --reason "asked by email"   # one address
uv run outreel-agent unsubscribe shop.example                                  # a whole domain (a URL works too)
uv run outreel-agent suppressions list                                         # every entry, oldest first
```

- **What it blocks:** a lead is suppressed when its email address is on the list, or when its website domain or its email's domain is a listed domain or a subdomain of one (`acme.example` also covers `shop.acme.example` and `a@mail.acme.example`). `draft` and `approve` refuse such a lead (exit 1, one line; `draft` checks before any LLM call), and `leads import` skips it. A pending draft for a lead suppressed later can still be rejected.
- **State changes:** matching leads in `approved` (approved but not sent), `sent` or `replied` move to `unsubscribed` with a history note `unsubscribed: <value> (<reason>)`. Matching leads in other states keep their state; each is logged. Adding a value twice keeps the first entry.
- **Values:** anything with `@` is an email address (stored lower-cased, an international domain in its `xn--` form; either spelling matches); anything else is a domain or website, normalised like lead websites (`https://www.Shop.example/` = `shop.example`). Other values exit 1 with `Not suppressed: …`. Nothing is sent by these commands.

Modules: `leads` (states, allowed transitions, domain normalisation, `LeadInput`), `store` (`LeadStore`, drafts, the suppression list), `importer` (`import_csv`), `enrich` (`read_site`, `pick_email`), `qualify` (the lead rules), `score` (`LeadScore`, `score_lead`), `demo` (`prepare_demo`, `render_demo`), `drafts` (`IntroDraft`, `draft_intro`, the template and edit checks), `outbox` (the `.eml` files), `triage` (`find_opt_out`, `triage_reply`), `todo` (the operator's next steps), `stats` (`funnel`), `evals` (evaluation cases, checks and runner), `exporter` (`export_csv`), `backup` (`back_up`), `costs` (LLM cost per lead), `settings` (`AgentSettings`), `cli`.

Tests live in `apps/agent/tests/` and use a SQLite file in a temporary folder and a Pydantic AI `FunctionModel` in place of the LLM; no network. From the repository root: `uv run pytest apps/agent/tests`.

## How it will be built

- Every LLM step calls the gateway's one public method, `outreel_llm.LLM.generate(task, instructions=..., prompt=..., output_type=...)`, with a Pydantic model as `output_type` (for example a lead score with a reason, or a drafted intro), so each reply arrives validated and typed. Which model serves each task stays in `config/llm.toml`.
- The command line is a [Typer](https://typer.tiangolo.com/) app, following the same conventions as `outreel-studio` ([CLI conventions](../../meta/03-design/cli.md)).
- Videos are rendered by calling `outreel_studio`; the agent never talks to an LLM provider directly.

## Pipeline

| Step | How | LLM task in `config/llm.toml` |
|---|---|---|
| 1. Lead sources | CSV import, also of exports with other headers (done). Planned: search APIs. No scraping of sites whose terms forbid it. | none |
| 2. Enrich | Fetch the lead's public website, extract products, photos and contact (done) | none |
| 3. Filter | Hard rules: niche, has contact, not contacted before, not suppressed (done) | none |
| 4. Score | Rank leads and pick the product to demo (done) | `lead_score` |
| 5. Demo | Script + render with Outreel Studio, reviewed in between (done) | `video_script` |
| 6. Draft intro | Fixed template plus 2-3 personalised sentences (done) | `outreach_message` |
| 7. Review and send | A human approves each message and sends it from their mail client (done). Planned: rate-limited sending with an unsubscribe link. Social DMs are copied by hand, never sent by a bot. | none |
| 8. Replies | Sort replies (interested, pricing question, not now, unsubscribe) and draft answers; replies are pasted by hand (done) | `reply_triage` |

## Cost rules

- Code does the scraping, filtering and rendering; the LLM only reads short, pre-trimmed text.
- No free-roaming browsing loops.
- Stable instructions go first in every prompt so provider-side prompt caching applies.
- Every call is written to the cost ledger: `uv run outreel-llm usage`.
