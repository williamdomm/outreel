"""Router behaviour with fake providers: no network, no keys, no cost."""

import json

import pytest

from outreel_llm.providers import Provider
from outreel_llm.router import LLM, NoProviderAvailable, _parse_json
from outreel_llm.types import Completion, ModelConfig, Price, ProviderConfig, ProviderError

SCHEMA = {"type": "object", "required": ["title", "n"], "properties": {"title": {"type": "string"}, "n": {"type": "integer"}}}


class Fake(Provider):
    def __init__(self, name, replies, available=True):
        super().__init__(ProviderConfig(name=name, kind="openai", api_key_env=f"FAKE_{name.upper()}"))
        self.replies, self._available, self.calls = list(replies), available, 0

    @property
    def available(self):
        return self._available

    def complete(self, model, task, system, user, schema, max_tokens):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return Completion(text=reply, task=task, model=model.name, model_id=model.id, provider=self.cfg.name,
                          input_tokens=1000, output_tokens=100, cost_usd=model.price.cost(1000, 100, 0))


def make(providers, ledger=None):
    models = {n: ModelConfig(name=n, provider=n, id=f"{n}-id", price=Price(1.0, 2.0)) for n in providers}
    return LLM({p.cfg.name: p for p in providers.values()}, models, {"default": list(providers)}, ledger, verbose=False)


def test_first_available_model_is_used():
    a, b = Fake("a", ['{"title":"x","n":1}']), Fake("b", ['{"title":"y","n":2}'])
    assert make({"a": a, "b": b}).json("t", "s", "u", SCHEMA) == {"title": "x", "n": 1}
    assert (a.calls, b.calls) == (1, 0)


def test_falls_back_when_provider_fails():
    a, b = Fake("a", [ProviderError("down")]), Fake("b", ['{"title":"y","n":2}'])
    assert make({"a": a, "b": b}).json("t", "s", "u", SCHEMA)["title"] == "y"


def test_skips_models_without_key():
    a, b = Fake("a", [], available=False), Fake("b", ['{"title":"y","n":2}'])
    assert make({"a": a, "b": b}).json("t", "s", "u", SCHEMA)["n"] == 2
    assert a.calls == 0


def test_no_key_anywhere_is_a_clear_error():
    with pytest.raises(NoProviderAvailable):
        make({"a": Fake("a", [], available=False)}).complete("t", "s", "u")


def test_bad_json_is_retried_once():
    a = Fake("a", ["sorry, here you go", '```json\n{"title":"ok","n":3}\n```'])
    assert make({"a": a}).json("t", "s", "u", SCHEMA) == {"title": "ok", "n": 3}
    assert a.calls == 2


def test_wrong_types_are_rejected():
    a = Fake("a", ['{"title":"x","n":"three"}', '{"title":"x","n":"three"}'])
    with pytest.raises(ProviderError):
        make({"a": a}).json("t", "s", "u", SCHEMA)


def test_ledger_records_cost(tmp_path):
    ledger = tmp_path / "usage.jsonl"
    make({"a": Fake("a", ['{"title":"x","n":1}'])}, ledger).json("video_script", "s", "u", SCHEMA)
    row = json.loads(ledger.read_text())
    assert row["task"] == "video_script" and row["cost_usd"] == pytest.approx((1000 * 1.0 + 100 * 2.0) / 1e6)


def test_parse_json_finds_object_in_prose():
    assert _parse_json('Here it is: {"a": 1} hope that helps') == {"a": 1}


def test_cache_reads_are_cheaper():
    price = Price(input=0.30, output=1.20, cache_read=0.006)
    assert price.cost(1_000_000, 0, 900_000) == pytest.approx(0.1 * 0.30 + 0.9 * 0.006)


def test_shipped_config_loads(monkeypatch):
    for key in ("OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "DEEPSEEK_API_KEY"):
        monkeypatch.delenv(key, raising=False)
    llm = LLM.load(verbose=False)
    assert [m.name for m in llm.chain("video_script")][0] == "deepseek-flash"
    assert [m.name for m in llm.chain("unknown_task")] == llm.routes["default"]
