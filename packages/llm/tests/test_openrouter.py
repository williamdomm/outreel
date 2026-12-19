"""OpenRouter (``kind = "openrouter"``): the charge it reports reaches the cost ledger.

Every request goes to an in-process ``httpx2.MockTransport``; nothing leaves the machine.
"""

from __future__ import annotations

import functools
import json
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic import BaseModel, SecretStr
from pydantic_ai.models.openrouter import OpenRouterModel
from pydantic_ai.providers.openrouter import OpenRouterProvider

from outreel_llm import LLM
from outreel_llm import models as models_module
from outreel_llm.config import LLMConfig
from outreel_llm.ledger import read
from outreel_llm.models import build_model, model_settings

KEY = "sk-or-test-0123456789"

CONFIG = """
[ledger]
path = "data/usage.jsonl"

[providers.router]
kind = "openrouter"
base_url = "https://router.example/api/v1"
api_key_env = "OPENROUTER_API_KEY"

[models.flash]
provider = "router"
id = "vendor/flash-1"
output = "prompted"
price = { input = 1.0, output = 2.0 }
extra_body = { provider = { data_collection = "deny" } }

[routes]
default = ["flash"]
"""


class Out(BaseModel):
    x: int


def completion(content: str, usage: dict[str, Any]) -> dict[str, Any]:
    """An OpenRouter chat completion body with the given reply text and ``usage`` object."""
    return {
        "id": "gen-1",
        "object": "chat.completion",
        "created": 1_766_000_000,
        "model": "vendor/flash-1",
        "provider": "SomeHost",
        "choices": [
            {
                "index": 0,
                "finish_reason": "stop",
                "native_finish_reason": "stop",
                "message": {"role": "assistant", "content": content},
            }
        ],
        "usage": usage,
    }


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    root = tmp_path / "repo"
    (root / "config").mkdir(parents=True)
    (root / "config" / "llm.toml").write_text(CONFIG, encoding="utf-8")
    return root


class Router:
    """A fake OpenRouter: records request bodies and answers each with the next reply."""

    def __init__(self, replies: list[dict[str, Any]]) -> None:
        self.replies = iter(replies)
        self.requests: list[httpx2.Request] = []
        self.bodies: list[dict[str, Any]] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        self.bodies.append(json.loads(request.content))
        return httpx2.Response(200, json=next(self.replies))


def serve(monkeypatch: pytest.MonkeyPatch, router: Router) -> None:
    """Makes `build_model` send OpenRouter requests to ``router`` instead of the network."""
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(router))
    monkeypatch.setattr(
        models_module,
        "OpenRouterProvider",
        functools.partial(OpenRouterProvider, http_client=client),
    )


def test_builds_openrouter_model_with_config_url_and_key(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-shell")
    cfg = LLMConfig.from_toml(repo / "config" / "llm.toml")
    model = build_model(cfg.models["flash"], cfg.providers["router"], SecretStr("sk-config"))
    assert isinstance(model, OpenRouterModel)
    assert model.base_url.rstrip("/") == "https://router.example/api/v1"
    assert model.client.api_key == "sk-config"
    assert model.profile.get("default_structured_output_mode") == "prompted"


def test_settings_ask_for_usage_and_keep_extra_body(repo: Path) -> None:
    cfg = LLMConfig.from_toml(repo / "config" / "llm.toml")
    assert model_settings(cfg.models["flash"], cfg.providers["router"]) == {
        "max_tokens": 8000,
        "openrouter_usage": {"include": True},
        "extra_body": {"provider": {"data_collection": "deny"}},
    }


def test_ledger_records_the_cost_openrouter_reports(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    usage = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100, "cost": 0.0123}
    router = Router([completion('{"x": 7}', usage)])
    serve(monkeypatch, router)

    llm = LLM.load(repo / "config" / "llm.toml")
    assert llm.generate("default", instructions="Be brief.", prompt="Go.", output_type=Out) == Out(
        x=7
    )

    [request] = router.requests
    assert str(request.url) == "https://router.example/api/v1/chat/completions"
    assert request.headers["authorization"] == f"Bearer {KEY}"
    [body] = router.bodies
    assert body["provider"] == {"data_collection": "deny"}
    assert body["usage"] == {"include": True}
    assert body["model"] == "vendor/flash-1"

    [row] = read(repo / "data" / "usage.jsonl")
    assert (row.model, row.provider) == ("flash", "router")
    assert (row.input_tokens, row.output_tokens) == (1000, 100)
    # The config price would give (1000 * 1.0 + 100 * 2.0) / 1e6 = 0.0012.
    assert row.cost_usd == pytest.approx(0.0123)


def test_byok_cost_adds_the_upstream_charge(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    usage = {
        "prompt_tokens": 10,
        "completion_tokens": 5,
        "total_tokens": 15,
        "cost": 0.001,
        "is_byok": True,
        "cost_details": {"upstream_inference_cost": 0.02},
    }
    serve(monkeypatch, Router([completion('{"x": 1}', usage)]))
    LLM.load(repo / "config" / "llm.toml").generate(
        "default", instructions="Be brief.", prompt="Go.", output_type=Out
    )
    [row] = read(repo / "data" / "usage.jsonl")
    assert row.cost_usd == pytest.approx(0.021)


def test_output_retry_sums_both_reported_charges(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    usage = {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15, "cost": 0.004}
    router = Router([completion('{"x": "nope"}', usage), completion('{"x": 2}', usage)])
    serve(monkeypatch, router)
    LLM.load(repo / "config" / "llm.toml").generate(
        "default", instructions="Be brief.", prompt="Go.", output_type=Out
    )
    assert len(router.requests) == 2
    [row] = read(repo / "data" / "usage.jsonl")
    assert row.cost_usd == pytest.approx(0.008)


def test_no_reported_cost_falls_back_to_config_price(
    repo: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    usage = {"prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100}
    serve(monkeypatch, Router([completion('{"x": 3}', usage)]))
    LLM.load(repo / "config" / "llm.toml").generate(
        "default", instructions="Be brief.", prompt="Go.", output_type=Out
    )
    [row] = read(repo / "data" / "usage.jsonl")
    assert row.cost_usd == pytest.approx(0.0012)
