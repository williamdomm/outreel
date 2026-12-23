"""``[timeouts]``: a provider that never answers costs its time limit, not the whole call.

The hanging fakes sleep for `HANG` seconds, so a limit that is not applied fails the elapsed
time check by a wide margin, however slow the machine.
"""

from __future__ import annotations

import asyncio
import functools
import json
import time
from pathlib import Path

import httpx2
import pytest
from pydantic import BaseModel, SecretStr
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.providers.openai import OpenAIProvider

from outreel_llm import LLM, LLMError
from outreel_llm import gateway as gateway_module
from outreel_llm import models as models_module
from outreel_llm.config import ModelConfig, ProviderConfig
from outreel_llm.ledger import read

HANG = 60.0
SOON = 20.0


class Out(BaseModel):
    x: int


@pytest.fixture(autouse=True)
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_A_KEY", "sk-a-0123456789")
    monkeypatch.setenv("TEST_B_KEY", "sk-b-0123456789")


@pytest.fixture
def seen(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, object]]:
    """Makes ``cheap`` hang and ``smart`` answer; lists each request's alias and time limit."""
    requests: list[tuple[str, object]] = []

    def build(cfg: ModelConfig, provider: ProviderConfig, api_key: SecretStr) -> Model:
        async def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            requests.append((cfg.alias, (info.model_settings or {}).get("request_timeout")))
            if cfg.alias == "cheap":
                await asyncio.sleep(HANG)
            return ModelResponse(parts=[TextPart('{"x": 1}')])

        profile = ModelProfile(
            default_structured_output_mode=cfg.output, supports_json_schema_output=True
        )
        return FunctionModel(reply, model_name=cfg.id, profile=profile)

    monkeypatch.setattr(gateway_module, "build_model", build)
    return requests


def _load(config_path: Path, timeouts: str) -> LLM:
    with config_path.open("a", encoding="utf-8") as f:
        f.write(f'hang = ["cheap"]\n[timeouts]\n{timeouts}\n')
    return LLM.load(config_path)


def _generate(llm: LLM, task: str = "default") -> Out:
    return llm.generate(task, instructions="Be brief.", prompt="Go.", output_type=Out)


def test_hanging_model_falls_back(
    config_path: Path, repo: Path, seen: list[tuple[str, object]]
) -> None:
    llm = _load(config_path, "request_seconds = 0.2")
    started = time.monotonic()
    assert _generate(llm) == Out(x=1)
    assert time.monotonic() - started < SOON
    assert seen == [("cheap", 0.2), ("smart", 0.2)]
    [row] = read(repo / "data" / "usage.jsonl")
    assert row.model == "smart"


def test_route_limit_overrides_the_general_one(
    config_path: Path, seen: list[tuple[str, object]]
) -> None:
    llm = _load(config_path, f"request_seconds = {HANG}\n[timeouts.tasks]\ndefault = 0.2")
    started = time.monotonic()
    assert _generate(llm) == Out(x=1)
    assert _generate(llm, "solo") == Out(x=1)
    assert time.monotonic() - started < SOON
    assert seen == [("cheap", 0.2), ("smart", 0.2), ("smart", HANG)]


def test_only_model_hanging_is_an_llm_error(
    config_path: Path, repo: Path, seen: list[tuple[str, object]]
) -> None:
    llm = _load(config_path, "request_seconds = 0.2")
    with pytest.raises(LLMError, match=r"'hang' failed \(cheap\): ModelRequestTimeout"):
        _generate(llm, "hang")
    assert not (repo / "data" / "usage.jsonl").exists()


def test_limit_applies_to_the_real_client(
    config_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The real OpenAI client on a transport that never answers; the limit is not sent on."""
    bodies: list[dict[str, object]] = []

    async def never(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        await asyncio.sleep(HANG)
        return httpx2.Response(500)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(never))
    monkeypatch.setattr(
        models_module, "OpenAIProvider", functools.partial(OpenAIProvider, http_client=client)
    )
    llm = _load(config_path, "request_seconds = 0.5")
    started = time.monotonic()
    with pytest.raises(LLMError, match="ModelRequestTimeout"):
        _generate(llm, "hang")
    assert time.monotonic() - started < SOON
    [body] = bodies
    assert not {"timeout", "request_timeout"} & set(body)
