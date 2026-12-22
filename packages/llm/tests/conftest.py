"""Shared fixtures: a small config file, a clean environment and no stray ``.env`` files."""

from __future__ import annotations

from pathlib import Path

import pytest

KEY_VARS = (
    "OPENROUTER_API_KEY",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
    "TEST_A_KEY",
    "TEST_B_KEY",
)

CONFIG = """
[ledger]
path = "data/usage.jsonl"

[providers.alpha]
kind = "openai"
base_url = "https://alpha.example/v1"
api_key_env = "TEST_A_KEY"

[providers.beta]
kind = "anthropic"
base_url = "https://beta.example"
api_key_env = "TEST_B_KEY"

[models.cheap]
provider = "alpha"
id = "alpha/cheap-1"
output = "prompted"
price = { input = 1.0, output = 2.0, cache_read = 0.1 }

[models.smart]
provider = "beta"
id = "claude-smart"
effort = "low"
price = { input = 3.0, output = 15.0 }

[routes]
default = ["cheap", "smart"]
solo = ["smart"]
"""


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Runs every test in an empty folder with no keys and no config override."""
    for var in (*KEY_VARS, "OUTREEL_LLM_CONFIG", "OUTREEL_LOG_LEVEL", "OUTREEL_LOG_FORMAT"):
        monkeypatch.delenv(var, raising=False)
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A fake repository root holding ``config/llm.toml``."""
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "config" / "llm.toml").write_text(CONFIG, encoding="utf-8")
    return root


@pytest.fixture
def config_path(repo: Path) -> Path:
    """Path of the fake repository's config file."""
    return repo / "config" / "llm.toml"
