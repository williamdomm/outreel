# ADR-0009: Engineering standards and tech stack

- **Status:** accepted
- **Date:** 2026-12-16

## Context

Outreel is an open-source project maintained by one person and meant to attract contributors. Contributors judge a repository in minutes: does it lint, type-check and test in CI, is it obvious how to run it, are the rules written down. The owner chose to stay on Python (a Rust rewrite was considered and rejected: the work is I/O and orchestration around ffmpeg, TTS and LLM APIs, where Python's libraries matter more than raw speed), to organise the codebase the way large engineering organisations do, and to prefer well-known community libraries over hand-written code.

## Decision

**Language and layout**

- Python 3.11+ (CI also runs 3.12). uv workspace as in [ADR-0001](0001-monorepo-uv-workspace.md); `src/` layout per package; tests beside each package (`packages/llm/tests`, `apps/studio/tests`); a `py.typed` marker in every package.
- Style: [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html) naming and Google-style docstrings; full type hints; small single-purpose modules. Line length 100 (a deliberate deviation from Google's 80, enforced by the formatter).

**Libraries (community standards)**

| Concern | Choice |
|---|---|
| Data models and validation | Pydantic v2 |
| Settings and secrets | pydantic-settings (`SecretStr` for keys) |
| LLM calls, structured output, fallbacks | Pydantic AI ([ADR-0008](0008-pydantic-ai-gateway.md)) |
| CLI | Typer |
| Logging | stdlib `logging`, configured once per CLI with `rich.logging.RichHandler` to stderr (Rich already comes with Typer); libraries only call `logging.getLogger(__name__)` |
| Video, images, voice | unchanged ([ADR-0004](0004-local-rendering-bundled-ffmpeg.md)): imageio-ffmpeg, Pillow, edge-tts |

structlog was considered for logging; it is excellent for services shipping JSON logs, but these are local CLIs where human-readable output matters, and stdlib logging with RichHandler needs no extra dependency. (Later addition: `OUTREEL_LOG_FORMAT=json` writes JSON lines with a small stdlib formatter in `outreel_llm.log`, still without structlog.)

**Tooling**

| Concern | Tool | Gate |
|---|---|---|
| Environments, lockfile | uv | `uv lock --check` |
| Lint | Ruff (pycodestyle, Pyflakes, isort, pep8-naming, pydocstyle with Google convention, pyupgrade, bugbear, simplify, comprehensions, pytest-style, pathlib, Ruff-specific rules) | `uv run ruff check .` |
| Format | Ruff formatter | `uv run ruff format --check .` |
| Types | mypy `strict = true` with the Pydantic mypy plugin | `uv run mypy` |
| Tests | pytest + pytest-cov + pytest-xdist | `uv run pytest -n auto --cov` with a fail-under threshold (NFR-13) |
| Local hooks | pre-commit (Ruff, mypy, whitespace/YAML/TOML checks) | `uv run pre-commit run --all-files` |
| CI | GitHub Actions: lint, format check, type check, tests on Python 3.11 and 3.12 on Ubuntu (`ci.yml`); tests on Python 3.12 on macOS (`macos.yml`); pip-audit on the locked packages (`audit.yml`) | `ci.yml` required on every push and pull request; `macos.yml` weekly and on demand; `audit.yml` on every push and pull request, weekly and on demand |
| Dependency updates | Dependabot (uv and GitHub Actions ecosystems, weekly) | |

Unit tests never touch the network, never need API keys and never call a real LLM (Pydantic AI `TestModel` / `FunctionModel`). The demo render with real Edge TTS needs network, so it stays a documented manual check; CI instead runs a hermetic end-to-end render (`apps/studio/tests/test_render_e2e.py`, marker `render`) with the bundled ffmpeg, a stubbed TTS and whatever font libass substitutes.

**Project hygiene**

- Conventional Commits (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`, `ci:`), described in `CONTRIBUTING.md`.
- `CHANGELOG.md` in [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format with an `Unreleased` section; Semantic Versioning.
- `.editorconfig`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md` (Contributor Covenant 2.1), `SECURITY.md` (GitHub private vulnerability reporting), `.github/CODEOWNERS` (`* @williamdomm`), issue templates (bug, feature) and a pull request template with a checklist mirroring the CI gates.
- Docs live in `meta/`; when code and docs disagree, the pull request that changes the code fixes the docs (see [meta/README.md](../README.md)).

## Alternatives considered

| Option | Why not |
|---|---|
| Rust | Faster, but the bottlenecks are ffmpeg, TTS and LLM latency; fewer libraries for this domain; slower iteration for a one-person project |
| Black + isort + Flake8 | Three tools where Ruff is one, faster, and covers the same rules |
| Pyright instead of mypy | Both fine; mypy has the official Pydantic plugin and is the more common CI gate in Python projects |
| Standard-library argument parser (status quo) | No type-driven parameters, more boilerplate, weaker help output and testing story than Typer's `CliRunner` |
| structlog | See above; reconsider when a long-running service with log shipping exists |
| Poetry / pip-tools | uv already chosen (ADR-0001); faster and handles workspaces |

## Consequences

- One command set (`ruff`, `mypy`, `pytest`) is the definition of done, locally and in CI.
- Strict typing slows the first migration and needs stub overrides for untyped dependencies (`edge_tts`, `imageio_ffmpeg`), declared in `pyproject.toml` rather than scattered `type: ignore`.
- New dependencies are a review topic: a library must be maintained, widely used and typed, or the pull request explains why.
