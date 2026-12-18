"""Shared fixtures: no API keys, no config override and a scratch working directory."""

from __future__ import annotations

import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from outreel_llm import LLM

KEY_VARS = ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Runs every test in an empty folder with no keys, so no real LLM can be reached."""
    for var in (
        *KEY_VARS,
        "OUTREEL_LLM_CONFIG",
        "OUTREEL_LOG_LEVEL",
        "OUTREEL_FONTS_DIR",
        "OUTREEL_SUBTITLE_FONT",
    ):
        monkeypatch.delenv(var, raising=False)
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)


REPO_CONFIG = Path(__file__).resolve().parents[3] / "config" / "llm.toml"


def draft(image: int = 0) -> dict[str, Any]:
    """A script draft as a model would return it."""
    return {
        "title": "Bottle",
        "scenes": [{"text": "Stay cold all day.", "image": image, "headline": "Ice"}],
        "caption": "Meet the bottle.",
        "hashtags": ["bottle", "#cold drinks"],
    }


@pytest.fixture
def make_llm(tmp_path: Path) -> Callable[..., LLM]:
    """Builds gateways on a copy of the repo config whose every call a fake model serves.

    ``make(image, seen)`` returns a gateway whose fake model answers with `draft(image)`
    and appends the messages it receives to ``seen``. The ledger lands in ``tmp_path``.
    """
    config = tmp_path / "config" / "llm.toml"
    config.parent.mkdir()
    shutil.copy(REPO_CONFIG, config)

    def make(image: int = 0, seen: list[list[ModelMessage]] | None = None) -> LLM:
        def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            if seen is not None:
                seen.append(messages)
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, draft(image))])

        return LLM.load(config, model_override=FunctionModel(reply))

    return make
