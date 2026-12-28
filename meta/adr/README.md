# Architecture Decision Records

One file per decision. Copy [0000-template.md](0000-template.md), take the next number, and link it here.

| ADR | Decision | Status |
|---|---|---|
| [0001](0001-monorepo-uv-workspace.md) | One repository, three Python packages in a uv workspace | accepted |
| [0002](0002-provider-agnostic-llm-gateway.md) | Provider-agnostic LLM gateway with config-driven routes | partially superseded by 0008 |
| [0003](0003-default-model-routes.md) | DeepSeek V4.1 Flash via OpenRouter by default, Claude as fallback | accepted |
| [0004](0004-local-rendering-bundled-ffmpeg.md) | Local rendering with bundled ffmpeg, Pillow and Edge TTS | accepted |
| [0005](0005-json-output-strategy.md) | Structured JSON output with graceful degradation | mechanics superseded by 0008 |
| [0006](0006-human-in-the-loop-and-compliance.md) | Humans approve content and outreach; no re-uploads, no bot DMs | accepted |
| [0007](0007-service-first-positioning.md) | Service toolkit, not a video SaaS | accepted |
| [0008](0008-pydantic-ai-gateway.md) | Pydantic AI replaces the hand-written gateway internals; config-driven routing kept | accepted |
| [0009](0009-engineering-standards-and-tech-stack.md) | Engineering standards and tech stack (Ruff, mypy strict, pytest, CI, Pydantic, Typer, logging) | accepted |
| [0010](0010-sqlite-sqlalchemy-lead-store.md) | SQLite through the SQLAlchemy 2 ORM as the lead store, with append-only state history | accepted |
| [0011](0011-local-web-interface.md) | A local, server-rendered web interface on FastAPI and Jinja2 | accepted |
