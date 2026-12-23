# Contributing to Outreel

Thanks for helping. This guide covers setup, the checks every change must pass, and how changes get merged. The rules behind it are recorded in [ADR-0009](meta/adr/0009-engineering-standards-and-tech-stack.md).

## Setup

You need [uv](https://docs.astral.sh/uv/) and Python 3.11 or newer (uv can install Python for you).

```bash
git clone https://github.com/williamdomm/outreel.git
cd outreel
uv sync                     # installs all workspace packages and the dev tools
uv run pre-commit install   # runs the checks below on every commit
```

API keys are only needed to call real LLMs. Copy `.env.example` to `.env` for that; `.env` is git-ignored and must never be committed. Tests never need keys. A new `OUTREEL_*` setting or key variable must be listed in `.env.example`; `tests/test_env_example.py` checks that.

## The gates

A change is done when all of these pass. CI runs the same commands on every push and pull request (Python 3.11 and 3.12 on Ubuntu). The tests also run on Python 3.12 on macOS in a separate workflow (`.github/workflows/macos.yml`) every week and on demand (Actions → macOS → Run workflow), because macOS runners are often not assigned in time and would turn push CI red without running anything.

```bash
uv lock --check                 # lockfile matches pyproject.toml
uv run ruff check .             # lint (pycodestyle, Pyflakes, isort, naming, Google docstrings, ...)
uv run ruff format --check .    # format (line length 100)
uv run mypy                     # type check, strict mode
uv run pytest -n auto --cov     # tests and coverage, in up to 4 processes
uv run pre-commit run --all-files   # everything above that runs as a hook, plus whitespace/YAML/TOML checks
```

`uv run ruff check . --fix` and `uv run ruff format .` fix most lint and format findings for you.

### Dependency audit

A separate workflow (`.github/workflows/audit.yml`) runs [pip-audit](https://github.com/pypa/pip-audit) on every package pinned in `uv.lock` (all workspace members and the dev tools) on every push and pull request, every Monday and on demand (Actions → Audit → Run workflow), so advisories published after a change still turn up. Run the same check locally with `make audit`, or:

```bash
uv export --frozen --no-hashes --all-packages --no-emit-workspace --quiet \
  | uv tool run --from pip-audit==2.10.1 pip-audit --strict --disable-pip --no-deps -r /dev/stdin
```

It needs network (it queries the PyPI advisory data), so it is not part of `make check`. When it reports a vulnerability, upgrade the package in the lock (`uv lock --upgrade-package NAME`), run the gates, and list the fix under `Security` in the changelog. If no fixed version exists yet, say so in the pull request. The pip-audit version is pinned in both the workflow and the `Makefile`; bump them together.

### Make shortcuts

The root [`Makefile`](Makefile) wraps the same uv commands; run `make` (or `make help`) to list the targets:

| Target | Runs |
| --- | --- |
| `make install` | `uv sync` |
| `make fmt` | `ruff check . --fix`, then `ruff format .` |
| `make lint` | `uv lock --check`, `ruff check .`, `ruff format --check .` |
| `make type` | `mypy` (strict) |
| `make test` | `pytest -n auto` |
| `make cov` | `pytest -n auto --cov` (fails below 80 %) |
| `make check` | `lint`, `type` and `test`, stopping at the first failure |
| `make audit` | `uv export` of the lock piped into `pip-audit` (known vulnerabilities; needs network) |
| `make demo` | the demo images, then the demo render (needs network for Edge TTS) |
| `make clean` | caches, coverage files, `*_work/` folders and the generated demo images and video |

`make` is optional: every target is a plain `uv run` command you can type yourself.

`uv run pytest` includes a hermetic end-to-end render (`apps/studio/tests/test_render_e2e.py`, marker `render`, a few seconds; skip it with `-m "not render"`): two scenes through the bundled ffmpeg with a stubbed TTS, then the output is probed for size, H.264, AAC and duration. The demo render with real Edge TTS needs network, so it stays a manual check. Run it when you touch `outreel_studio`:

```bash
uv run python apps/studio/examples/demo/make_images.py
uv run outreel-studio render apps/studio/examples/demo/product.json apps/studio/examples/demo/script.json
```

or simply `make demo`.

## Code standards

- Follow the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html): Google-style docstrings on public modules, classes and functions; full type hints; small single-purpose modules.
- Prefer well-known, maintained, typed community libraries over hand-written code. A new dependency is a review topic: explain why in the pull request.
- Untyped third-party modules are declared in `[tool.mypy]` overrides in `pyproject.toml`. Any `# type: ignore` must name the error code and give a reason.
- Tests are hermetic: no network, no API keys, no real LLM calls (use fakes or Pydantic AI `TestModel` / `FunctionModel`).
  Network access is blocked by [pytest-socket](https://github.com/miketheman/pytest-socket): `addopts` in the root `pyproject.toml` passes `--disable-socket --allow-unix-socket`, so any test that opens a network socket or resolves a host fails with `SocketBlockedError` (Unix sockets stay allowed for asyncio and subprocesses). Mock the network instead; a test that truly needs a localhost socket may use `@pytest.mark.enable_socket` with a comment saying why.
- Tests must not share state: `-n auto` ([pytest-xdist](https://pytest-xdist.readthedocs.io/)) spreads them over one process per CPU, at most 4 (`--maxprocesses` in `addopts`), in no fixed order. Write only below `tmp_path`. Leave `-n` out for a single file or to use `--pdb`.
- Provider base URLs always come from `config/llm.toml`, never from the shell environment.

## Commits, branches and pull requests

1. Open an issue first for anything larger than a small fix, so the approach can be agreed.
2. Branch from `main` (`feat/short-name`, `fix/short-name`, `docs/short-name`).
3. Write commits in [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/) form: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`, `ci:`, optionally scoped (`feat(studio): ...`). Mark breaking changes with `!` or a `BREAKING CHANGE:` footer.
4. Open a pull request against `main`; its title is a Conventional Commit too. Fill in the template checklist.
5. CI must be green and the code owner must approve before merge.

## Design decisions (ADRs)

Product, architecture and design documents live in [`meta/`](meta/README.md). A change to a design decision (a new library, a new module boundary, a change in behaviour users rely on) is recorded as an Architecture Decision Record:

1. Copy [`meta/adr/0000-template.md`](meta/adr/0000-template.md) to the next free number.
2. Fill in context, decision, alternatives and consequences.
3. Add it to the index in [`meta/adr/README.md`](meta/adr/README.md) and mark any ADR it supersedes.

When code and docs disagree, the pull request that changes the code also fixes the README and `meta/`.

## Changelog

User-visible changes are listed in [`CHANGELOG.md`](CHANGELOG.md) under `## [Unreleased]`, in the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) sections (`Added`, `Changed`, `Deprecated`, `Removed`, `Fixed`, `Security`). Releases follow [Semantic Versioning](https://semver.org/).

### Releasing

A release bumps `version` in all four `pyproject.toml` files (the root and the three workspace packages) to the same value, renames `## [Unreleased]` to `## [X.Y.Z] - YYYY-MM-DD` with a fresh empty `## [Unreleased]` above it, and updates the link references at the bottom (`[Unreleased]: .../compare/vX.Y.Z...HEAD` and a new `[X.Y.Z]: ...` line). `tests/test_release_metadata.py` (part of `uv run pytest`) fails when the versions differ or the CHANGELOG heading or links for the current version are missing.

## Conduct and security

Everyone taking part follows the [Code of Conduct](CODE_OF_CONDUCT.md). Report vulnerabilities privately as described in [SECURITY.md](SECURITY.md), not in public issues.
