# ADR-0010: SQLite through the SQLAlchemy 2 ORM as the lead store

- **Status:** accepted
- **Date:** 2026-12-19

## Context

The agent needs to keep every lead and the history of its state from import to reply (FR-A1, FR-A9) so that each lead's path is auditable and unsubscribed or rejected leads are never contacted again ([ADR-0006](0006-human-in-the-loop-and-compliance.md)). It runs on one operator's laptop or a small server ([SAD](../02-architecture/sad.md), deployment view), with hundreds to a few thousand leads, one writer at a time, and no server to operate. The data will grow (demo paths, drafts, approvals, send results, replies), so the schema must be easy to extend. [ADR-0009](0009-engineering-standards-and-tech-stack.md) asks for well-known, typed libraries over hand-written code and for mypy strict to pass.

## Decision

- The lead store is one **SQLite** file, `data/agent.db` relative to the working directory by default, changed with `outreel-agent --db PATH` or `OUTREEL_AGENT_DB`. `data/` is git-ignored.
- It is read and written only through **SQLAlchemy 2** (`sqlalchemy>=2.1.10`) with the typed declarative ORM (`DeclarativeBase`, `Mapped[...]`, `mapped_column`), in `outreel_agent.store`. Callers get frozen Pydantic records (`LeadRecord`, `HistoryEntry`), never live ORM objects, so no session leaks out of the store.
- Two tables: `leads` (current state, unique normalised domain) and `state_changes` (history). **The history is append-only**, enforced in the database by SQLite triggers that abort `UPDATE` and `DELETE` on `state_changes`, not only by convention in code. A state change and the lead's new current state are written in one transaction. States are stored as text with a CHECK constraint.
- Allowed moves between states are the pipeline diagram in [agent-pipeline.md](../02-architecture/agent-pipeline.md), held in code (`outreel_agent.leads.TRANSITIONS`).
- Only public business contact data is stored: name, website, optional business email, optional niche.
- Tables are created with `metadata.create_all` on first use. Schema migrations (Alembic, which is built on SQLAlchemy) will be added with the first change to an existing table.

## Alternatives considered

| Option | Why not |
|---|---|
| Plain `sqlite3` with hand-written SQL | No typed models; every query and row mapping written and kept in step by hand; against ADR-0009's preference for standard libraries |
| SQLModel | Thin layer over SQLAlchemy plus Pydantic; adds a dependency and its own typing quirks for little gain, since the store already returns Pydantic records |
| Peewee, Pony ORM | Smaller communities and weaker typing than SQLAlchemy 2 |
| JSONL or CSV files | No unique constraint, no transactions, whole-file rewrites to change a state; history integrity would rest on code alone |
| PostgreSQL | A server to run and back up for one operator and a few thousand rows; SQLAlchemy keeps the move open if a web UI with several users needs it |

## Consequences

- One file to back up or delete; no service to run; `uv sync` stays the only setup (NFR-3).
- Tests use a store in a temporary folder; no network, no fixtures server (NFR-14).
- The append-only rule holds even for tools that open the file directly; correcting a mistaken state means appending another change, never editing history.
- SQLite allows one writer at a time. Parallel stages that write leads will need short transactions, or a move to a server database through SQLAlchemy.

### Amendment (2026-12-20): locking mode

The `sqlite3` driver opens a transaction only before the first write, so two commands could both read a draft as pending and then both decide it (an `approve` and a `reject` of the same draft both succeeded, each appending a history row). The store now follows SQLAlchemy's documented pysqlite recipe: on connect, `isolation_level = None` turns off the driver's own `BEGIN` (the `foreign_keys` pragma is still set), and the `begin` event emits `BEGIN IMMEDIATE`, so every transaction, reads included, takes the write lock before its first read. Connections wait up to 10 seconds for the lock (`connect_args={"timeout": 10}`); a longer wait raises `StoreBusyError`, which the CLI reports in one line (exit 1). Reads now queue behind a writer as well; with one operator and short transactions this costs nothing noticeable. WAL mode was not turned on: it would let reads run beside a writer but adds `-wal` and `-shm` files next to the store, and a draft decision must read under the lock anyway.

### Amendment (2026-12-22): website data

Enriched leads also keep public product data from their website (title, description, text excerpt, products, photo URLs) and a business mailbox, in a new `enrichments` table, and their score and demo in `scores` and `demos`; addresses that look personal are not stored. `create_all` adds the tables to existing files, so no migration was needed.

- A schema change to an existing table will need an Alembic migration; until then new data goes into new tables.
