from __future__ import annotations

from pathlib import Path

import pytest
from anthropic import AsyncAnthropic
from pydantic import BaseModel, SecretStr
from pydantic_ai import NativeOutput, PromptedOutput, ToolOutput
from pydantic_ai.models.anthropic import AnthropicModel
from pydantic_ai.models.openai import OpenAIChatModel

from outreel_llm.config import LLMConfig
from outreel_llm.models import build_model, model_settings, output_spec


class Out(BaseModel):
    x: int


@pytest.fixture
def cfg(config_path: Path) -> LLMConfig:
    return LLMConfig.from_toml(config_path)


def test_anthropic_base_url_comes_from_config(
    cfg: LLMConfig, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://shell-proxy.invalid")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-shell")
    model = build_model(cfg.models["smart"], cfg.providers["beta"], SecretStr("sk-config"))
    assert isinstance(model, AnthropicModel)
    assert model.base_url is not None
    assert model.base_url.rstrip("/") == "https://beta.example"
    assert isinstance(model.client, AsyncAnthropic)
    assert model.client.api_key == "sk-config"
    assert model.model_name == "claude-smart"


def test_real_anthropic_config_ignores_shell_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://shell-proxy.invalid")
    repo_config = Path(__file__).resolve().parents[3] / "config" / "llm.toml"
    cfg = LLMConfig.from_toml(repo_config)
    model = build_model(cfg.models["claude-opus"], cfg.providers["anthropic"], SecretStr("k"))
    assert model.base_url is not None
    assert model.base_url.rstrip("/") == "https://api.anthropic.com"


def test_openai_base_url_comes_from_config(cfg: LLMConfig, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_BASE_URL", "https://shell-proxy.invalid/v1")
    model = build_model(cfg.models["cheap"], cfg.providers["alpha"], SecretStr("sk-config"))
    assert isinstance(model, OpenAIChatModel)
    assert model.base_url.rstrip("/") == "https://alpha.example/v1"
    assert model.client.api_key == "sk-config"


def test_profile_carries_output_mode(cfg: LLMConfig) -> None:
    cheap = build_model(cfg.models["cheap"], cfg.providers["alpha"], SecretStr("k"))
    smart = build_model(cfg.models["smart"], cfg.providers["beta"], SecretStr("k"))
    assert cheap.profile.get("default_structured_output_mode") == "prompted"
    assert smart.profile.get("default_structured_output_mode") == "native"


def test_settings_per_kind(cfg: LLMConfig) -> None:
    raw = cfg.model_dump()
    raw["models"]["cheap"]["extra_body"] = {"provider": {"data_collection": "deny"}}
    raw["providers"]["alpha"]["headers"] = {"X-Title": "outreel"}
    cfg = LLMConfig.model_validate(raw)
    openai_settings = model_settings(cfg.models["cheap"], cfg.providers["alpha"])
    assert openai_settings == {
        "max_tokens": 8000,
        "extra_body": {"provider": {"data_collection": "deny"}},
        "extra_headers": {"X-Title": "outreel"},
    }
    anthropic_settings = model_settings(cfg.models["smart"], cfg.providers["beta"])
    assert anthropic_settings == {"max_tokens": 8000, "anthropic_effort": "low"}


@pytest.mark.parametrize(
    ("mode", "marker"),
    [("native", NativeOutput), ("tool", ToolOutput), ("prompted", PromptedOutput)],
)
def test_output_mode_mapping(mode: str, marker: type) -> None:
    spec = output_spec(Out, mode)  # type: ignore[arg-type]
    assert isinstance(spec, marker)
    wrapped = spec.output if isinstance(spec, ToolOutput) else spec.outputs  # type: ignore[union-attr]
    assert wrapped is Out
