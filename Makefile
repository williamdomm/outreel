# Developer tasks for the Outreel uv workspace. Every target runs through uv.
# Run `make` or `make help` to list them. Works with the GNU make 3.81 that ships with macOS.

.DEFAULT_GOAL := help
SHELL := /bin/sh

UV ?= uv
DEMO := apps/studio/examples/demo
# Keep in step with PIP_AUDIT_VERSION in .github/workflows/audit.yml.
PIP_AUDIT_VERSION := 2.10.1

.PHONY: help install fmt lint type test cov check audit demo clean

help: ## Show this list of targets (default)
	@awk 'BEGIN {FS = ":.*## "} /^[a-zA-Z_-]+:.*## / {printf "  \033[36m%-8s\033[0m %s\n", $$1, $$2}' $(MAKEFILE_LIST)

install: ## Install every workspace package and the dev tools (uv sync)
	$(UV) sync

fmt: ## Fix lint findings that Ruff can fix, then format the code
	$(UV) run ruff check . --fix
	$(UV) run ruff format .

lint: ## Check the lockfile, lint and formatting without changing files
	$(UV) lock --check
	$(UV) run ruff check .
	$(UV) run ruff format --check .

type: ## Type check in strict mode (mypy)
	$(UV) run mypy

test: ## Run the tests (hermetic: no network, no API keys)
	$(UV) run pytest -n auto

cov: ## Run the tests with coverage (fails below 80 %)
	$(UV) run pytest -n auto --cov

check: lint type test ## Run lint, type and test in that order (stops at the first failure)

audit: ## Check every locked package for known vulnerabilities (pip-audit, needs network)
	$(UV) export --frozen --no-hashes --all-packages --no-emit-workspace --quiet \
		| $(UV) tool run --from pip-audit==$(PIP_AUDIT_VERSION) pip-audit \
		--strict --disable-pip --no-deps --progress-spinner off -r /dev/stdin

demo: ## Make the demo images and render the demo video (Edge TTS needs network)
	$(UV) run python $(DEMO)/make_images.py
	$(UV) run outreel-studio render $(DEMO)/product.json $(DEMO)/script.json

clean: ## Remove caches, coverage files, *_work folders and demo outputs
	rm -rf htmlcov .coverage .coverage.* coverage.xml
	find . -path ./.venv -prune -o -path ./.git -prune -o -type d \( -name __pycache__ -o -name .pytest_cache -o -name .mypy_cache -o -name .ruff_cache -o -name '*_work' \) -prune -exec rm -rf {} +
	rm -f $(DEMO)/*.jpg $(DEMO)/video.mp4 $(DEMO)/video.txt $(DEMO)/video.srt
