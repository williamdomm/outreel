from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel, SecretStr
from pydantic_ai.messages import (
    ModelMessage,
    ModelResponse,
    ModelResponsePart,
    TextPart,
    ToolCallPart,
)
from pydantic_ai.models import Model
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.usage import RequestUsage

from outreel_llm import LLM, LLMError, NoProviderAvailable
from outreel_llm import gateway as gateway_module
from outreel_llm import ledger as ledger_module
from outreel_llm.config import ModelConfig, Price, ProviderConfig
from outreel_llm.gateway import _Candidate, _reported_cost, _run_cost, _served_by
from outreel_llm.ledger import read

SECRET_A = "sk-test-alpha-0123456789"
SECRET_B = "sk-test-beta-9876543210"


class Out(BaseModel):
    x: int
    label: str


Behaviour = Callable[[list[ModelMessage], AgentInfo], ModelResponse]


def answer(data: dict[str, Any], **response_kwargs: Any) -> Behaviour:
    """A model function that returns ``data`` through whichever output channel is requested."""

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        part: ModelResponsePart
        if info.output_tools:
            part = ToolCallPart(info.output_tools[0].name, data)
        else:
            part = TextPart(json.dumps(data))
        return ModelResponse(parts=[part], **response_kwargs)

    return fn


def fail(status: int = 503) -> Behaviour:
    from pydantic_ai.exceptions import ModelHTTPError

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError(status, "fake", body={"error": "unavailable"})

    return fn


class FakeFactory:
    """Stands in for `build_model`: a FunctionModel per alias, recording the keys it was given."""

    def __init__(self, behaviours: dict[str, Behaviour]) -> None:
        self.behaviours = behaviours
        self.built: list[str] = []
        self.calls: dict[str, int] = {}

    def __call__(self, cfg: ModelConfig, provider: ProviderConfig, api_key: SecretStr) -> Model:
        self.built.append(cfg.alias)
        behaviour = self.behaviours.get(cfg.alias, fail())

        def counted(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            self.calls[cfg.alias] = self.calls.get(cfg.alias, 0) + 1
            return behaviour(messages, info)

        return FunctionModel(
            counted,
            model_name=cfg.id,
            profile=ModelProfile(
                default_structured_output_mode=cfg.output, supports_json_schema_output=True
            ),
        )


@pytest.fixture
def both_keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("TEST_A_KEY", SECRET_A)
    monkeypatch.setenv("TEST_B_KEY", SECRET_B)


def use(monkeypatch: pytest.MonkeyPatch, behaviours: dict[str, Behaviour]) -> FakeFactory:
    factory = FakeFactory(behaviours)
    monkeypatch.setattr(gateway_module, "build_model", factory)
    return factory


def generate(llm: LLM, task: str = "default", **kwargs: Any) -> Out:
    return llm.generate(task, instructions="Be brief.", prompt="Go.", output_type=Out, **kwargs)


def test_no_key_raises_with_env_vars(config_path: Path) -> None:
    llm = LLM.load(config_path)
    with pytest.raises(NoProviderAvailable) as exc:
        generate(llm)
    message = str(exc.value)
    assert "'default'" in message
    assert "cheap: no key in $TEST_A_KEY" in message
    assert "smart: no key in $TEST_B_KEY" in message
    assert isinstance(exc.value, LLMError)


def test_skips_models_without_key(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, repo: Path
) -> None:
    monkeypatch.setenv("TEST_B_KEY", SECRET_B)
    factory = use(monkeypatch, {"smart": answer({"x": 1, "label": "ok"})})
    llm = LLM.load(config_path)
    assert not llm.has_key("alpha")
    assert llm.has_key("beta")
    assert generate(llm) == Out(x=1, label="ok")
    assert factory.built == ["smart"]
    [row] = read(repo / "data" / "usage.jsonl")
    assert (row.task, row.model, row.model_id, row.provider) == (
        "default",
        "smart",
        "claude-smart",
        "beta",
    )


def test_key_from_repo_dotenv(config_path: Path, repo: Path) -> None:
    (repo / ".env").write_text(f"TEST_A_KEY={SECRET_A}\nTEST_B_KEY=\n", encoding="utf-8")
    llm = LLM.load(config_path)
    assert llm.has_key("alpha")
    assert not llm.has_key("beta")


def test_records_usage_and_cost(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, repo: Path, both_keys: None
) -> None:
    usage = RequestUsage(input_tokens=1000, output_tokens=200, cache_read_tokens=400)
    use(monkeypatch, {"cheap": answer({"x": 2, "label": "y"}, usage=usage)})
    llm = LLM.load(config_path)
    generate(llm, "cheap_only_route_absent")  # unknown task -> default route
    [row] = read(repo / "data" / "usage.jsonl")
    assert row.task == "cheap_only_route_absent"
    assert row.model == "cheap"
    assert (row.input_tokens, row.output_tokens, row.cache_read_tokens) == (1000, 200, 400)
    assert row.cost_usd == pytest.approx((600 * 1.0 + 400 * 0.1 + 200 * 2.0) / 1e6)
    assert row.seconds >= 0


def test_prefers_reported_cost(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, repo: Path, both_keys: None
) -> None:
    use(monkeypatch, {"cheap": answer({"x": 2, "label": "y"}, provider_details={"cost": 0.25})})
    generate(LLM.load(config_path))
    [row] = read(repo / "data" / "usage.jsonl")
    assert row.cost_usd == 0.25


def test_retries_invalid_output_once(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, both_keys: None
) -> None:
    bad, good = {"x": "not a number", "label": "y"}, {"x": 3, "label": "y"}
    replies: Iterator[dict[str, Any]] = iter([bad, good])

    def flaky(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return answer(next(replies))(messages, info)

    factory = use(monkeypatch, {"cheap": flaky, "smart": fail()})
    assert generate(LLM.load(config_path), "default") == Out(x=3, label="y")
    assert factory.calls["cheap"] == 2


def test_invalid_output_without_retries_is_llm_error(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, both_keys: None
) -> None:
    use(monkeypatch, {"smart": answer({"x": "nope", "label": "y"})})
    with pytest.raises(LLMError, match="smart"):
        generate(LLM.load(config_path), "solo", output_retries=0)


def test_falls_back_to_next_model(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, repo: Path, both_keys: None
) -> None:
    factory = use(monkeypatch, {"cheap": fail(), "smart": answer({"x": 4, "label": "z"})})
    assert generate(LLM.load(config_path)) == Out(x=4, label="z")
    assert factory.calls["cheap"] >= 1
    assert factory.calls["smart"] == 1
    [row] = read(repo / "data" / "usage.jsonl")
    assert (row.model, row.provider) == ("smart", "beta")


def test_every_model_failing_is_llm_error(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, repo: Path, both_keys: None
) -> None:
    use(monkeypatch, {"cheap": fail(503), "smart": fail(429)})
    with pytest.raises(LLMError, match="Every model for 'default' failed") as exc:
        generate(LLM.load(config_path))
    assert str(exc.value).count("ModelHTTPError") + str(exc.value).count("Error") >= 2
    assert not (repo / "data" / "usage.jsonl").exists()


def test_model_override_serves_every_task(config_path: Path, repo: Path) -> None:
    llm = LLM.load(config_path, model_override=TestModel())
    result = generate(llm, "anything")
    assert isinstance(result, Out)
    [row] = read(repo / "data" / "usage.jsonl")
    assert (row.task, row.provider, row.model) == ("anything", "test", "test")


def test_no_ledger_when_unset(config_path: Path, repo: Path) -> None:
    config_path.write_text(
        config_path.read_text().replace('path = "data/usage.jsonl"', ""), encoding="utf-8"
    )
    llm = LLM.load(config_path, model_override=TestModel())
    assert llm.ledger_path is None
    generate(llm)
    assert not (repo / "data").exists()


def test_ledger_write_failure_keeps_the_answer(
    config_path: Path, repo: Path, caplog: pytest.LogCaptureFixture
) -> None:
    llm = LLM.load(config_path, model_override=TestModel())
    assert llm.ledger_path is not None
    llm.ledger_path.mkdir(parents=True)  # a directory where the ledger file should be
    with caplog.at_level(logging.ERROR):
        result = generate(llm)
    assert isinstance(result, Out)
    [error] = [r for r in caplog.records if r.levelno == logging.ERROR]
    message = error.getMessage()
    assert str(llm.ledger_path) in message
    assert "undercount" in message
    assert "$0.00000" in message


def test_ledger_oserror_is_logged_not_raised(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def refuse(path: Path, record: object) -> None:
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(ledger_module, "append", refuse)
    llm = LLM.load(config_path, model_override=TestModel())
    with caplog.at_level(logging.ERROR):
        result = generate(llm, "anything")
    assert isinstance(result, Out)
    assert "No space left on device" in caplog.text
    assert "anything call" in caplog.text


def test_keys_never_logged_or_recorded(
    config_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    repo: Path,
    both_keys: None,
    caplog: pytest.LogCaptureFixture,
) -> None:
    use(monkeypatch, {"cheap": fail(), "smart": answer({"x": 5, "label": "k"})})
    with caplog.at_level(logging.DEBUG):
        generate(LLM.load(config_path))
    assert "default: smart" in caplog.text
    ledger_text = (repo / "data" / "usage.jsonl").read_text()
    for secret in (SECRET_A, SECRET_B):
        assert secret not in caplog.text
        assert secret not in ledger_text


def _candidate(alias: str, model_name: str) -> _Candidate:
    return _Candidate(alias, model_name, "p", None, TestModel(model_name=model_name))


def test_served_by_matches_names(caplog: pytest.LogCaptureFixture) -> None:
    cands = [_candidate("a", "vendor/a-1"), _candidate("b", "b-2")]
    assert _served_by(ModelResponse(parts=[], model_name="b-2"), cands).alias == "b"
    assert _served_by(ModelResponse(parts=[], model_name="b-2-20261201"), cands).alias == "b"
    with caplog.at_level(logging.WARNING):
        assert _served_by(ModelResponse(parts=[], model_name="mystery"), cands).alias == "a"
    assert "Could not tell" in caplog.text


def test_reported_cost_only_numbers() -> None:
    assert _reported_cost(ModelResponse(parts=[], provider_details={"cost": 1})) == 1.0
    assert _reported_cost(ModelResponse(parts=[], provider_details={"cost": "1"})) is None
    assert _reported_cost(ModelResponse(parts=[], provider_details={"cost": True})) is None
    assert _reported_cost(ModelResponse(parts=[])) is None


def test_reported_cost_adds_upstream_charge_for_byok() -> None:
    byok = {"cost": 0.001, "is_byok": True, "upstream_inference_cost": 0.02}
    assert _reported_cost(ModelResponse(parts=[], provider_details=byok)) == pytest.approx(0.021)
    not_byok = {"cost": 0.001, "upstream_inference_cost": 0.02}
    assert _reported_cost(ModelResponse(parts=[], provider_details=not_byok)) == 0.001


def test_run_cost_prices_each_response_by_its_own_model() -> None:
    """Reported charges are used as they are; the rest priced by the model that answered."""
    cheap = _Candidate(
        "cheap",
        "cheap-1",
        "p",
        ModelConfig(alias="cheap", provider="p", id="cheap-1", price=Price(input=1.0, output=2.0)),
        TestModel(model_name="cheap-1"),
    )
    smart = _Candidate(
        "smart",
        "smart-1",
        "p",
        ModelConfig(
            alias="smart", provider="p", id="smart-1", price=Price(input=10.0, output=20.0)
        ),
        TestModel(model_name="smart-1"),
    )
    usage = RequestUsage(input_tokens=1000, output_tokens=100)
    from_cheap = ModelResponse(parts=[], model_name="cheap-1", usage=usage)
    from_smart = ModelResponse(parts=[], model_name="smart-1", usage=usage)
    reported = ModelResponse(
        parts=[], model_name="smart-1", usage=usage, provider_details={"cost": 0.5}
    )
    cands = [cheap, smart]
    assert _run_cost([from_cheap, from_smart], cands) == pytest.approx(
        (1000 * 1.0 + 100 * 2.0) / 1e6 + (1000 * 10.0 + 100 * 20.0) / 1e6
    )
    assert _run_cost([reported, from_cheap], cands) == pytest.approx(0.5 + 0.0012)
    assert _run_cost([reported, reported], cands) == 1.0
    assert _run_cost([], cands) == 0.0


def reply(text: str, **response_kwargs: Any) -> Behaviour:
    """A model function that answers with plain text."""

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return ModelResponse(parts=[TextPart(text)], **response_kwargs)

    return fn


def test_ping_reports_the_model_that_answered(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, repo: Path, both_keys: None
) -> None:
    usage = RequestUsage(input_tokens=20, output_tokens=2)
    factory = use(monkeypatch, {"cheap": fail(), "smart": reply("pong", usage=usage)})
    llm = LLM.load(config_path)
    text, record = llm.ping()
    assert text == "pong"
    assert factory.calls == {"cheap": 1, "smart": 1}
    assert (record.task, record.model, record.provider) == ("default", "smart", "beta")
    assert (record.input_tokens, record.output_tokens) == (20, 2)
    assert record.cost_usd == pytest.approx((20 * 3.0 + 2 * 15.0) / 1e6)
    assert read(repo / "data" / "usage.jsonl") == [record]


@pytest.mark.usefixtures("both_keys")
def test_for_evaluation_pins_a_model_and_reports_calls(
    config_path: Path, monkeypatch: pytest.MonkeyPatch, repo: Path
) -> None:
    use(monkeypatch, {alias: answer({"x": 1, "label": alias}) for alias in ("cheap", "smart")})
    llm = LLM.load(config_path)
    calls: list[tuple[ledger_module.UsageRecord, object]] = []
    pinned = llm.for_evaluation(
        lambda record, output: calls.append((record, output)), model="smart"
    )
    assert generate(pinned).label == "smart"
    [(record, output)] = calls
    assert (record.model, output) == ("smart", Out(x=1, label="smart"))
    assert read(repo / "data" / "usage.jsonl") == [record]
    # The gateway it came from keeps its routes and reports nothing.
    assert generate(llm).label == "cheap"
    assert len(calls) == 1


def test_reference_is_recorded_but_not_sent(config_path: Path, repo: Path) -> None:
    seen: list[ModelMessage] = []

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        seen.extend(messages)
        return answer({"x": 1, "label": "ok"})(messages, info)

    llm = LLM.load(config_path, model_override=FunctionModel(fn))
    generate(llm, reference="lead:3")
    generate(llm)
    assert [row.reference for row in read(repo / "data" / "usage.jsonl")] == ["lead:3", None]
    assert "lead:3" not in str(seen)


@pytest.mark.parametrize(
    "bad", ["", "lead", "lead:", "lead:info@shop.example", "Jane Doe", "a:b c"]
)
def test_reference_has_no_room_for_personal_data(config_path: Path, repo: Path, bad: str) -> None:
    llm = LLM.load(config_path, model_override=FunctionModel(answer({"x": 1, "label": "ok"})))
    with pytest.raises(ValueError, match="kind and an id"):
        generate(llm, reference=bad)
    assert not (repo / "data" / "usage.jsonl").exists()
