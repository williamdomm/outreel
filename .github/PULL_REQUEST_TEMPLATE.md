## Summary

<!-- What does this change and why? -->

## Linked issue / requirement

<!-- e.g. Closes #12; implements FR-3 / NFR-12 from meta/01-product/requirements.md -->

## Checklist

- [ ] Title follows [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`, `refactor:`, `test:`, `chore:`, `ci:`)
- [ ] `uv run ruff check .` passes
- [ ] `uv run ruff format --check .` passes
- [ ] `uv run mypy` passes
- [ ] `uv run pytest -n auto --cov` passes (no network, no API keys, no real LLM calls)
- [ ] README and `meta/` updated to match the code (new decisions recorded as an ADR)
- [ ] `CHANGELOG.md` updated under `Unreleased` for user-visible changes
