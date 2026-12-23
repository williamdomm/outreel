from __future__ import annotations

import re
import tomllib
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from outreel_llm.config import ConfigError, LLMConfig, Price, find_config


def _raw(config_path: Path) -> dict[str, Any]:
    return tomllib.loads(config_path.read_text(encoding="utf-8"))


def test_loads_and_fills_names(config_path: Path) -> None:
    cfg = LLMConfig.from_toml(config_path)
    assert cfg.providers["alpha"].name == "alpha"
    assert cfg.models["cheap"].alias == "cheap"
    assert cfg.models["cheap"].output == "prompted"
    assert cfg.models["smart"].output == "native"
    assert cfg.models["smart"].max_tokens == 8000
    assert cfg.ledger.path == Path("data/usage.jsonl")


def test_route_falls_back_to_default(config_path: Path) -> None:
    cfg = LLMConfig.from_toml(config_path)
    assert [m.alias for m in cfg.route("solo")] == ["smart"]
    assert [m.alias for m in cfg.route("unknown_task")] == ["cheap", "smart"]


def test_unknown_provider_rejected(config_path: Path) -> None:
    raw = _raw(config_path)
    raw["models"]["cheap"]["provider"] = "nope"
    with pytest.raises(ValidationError, match="unknown provider 'nope'"):
        LLMConfig.model_validate(raw)


def test_unknown_route_model_rejected(config_path: Path) -> None:
    raw = _raw(config_path)
    raw["routes"]["solo"] = ["ghost"]
    with pytest.raises(ValidationError, match="unknown model 'ghost'"):
        LLMConfig.model_validate(raw)


def test_empty_route_rejected(config_path: Path) -> None:
    raw = _raw(config_path)
    raw["routes"]["solo"] = []
    with pytest.raises(ValidationError, match="empty"):
        LLMConfig.model_validate(raw)


def test_missing_default_rejected(config_path: Path) -> None:
    raw = _raw(config_path)
    del raw["routes"]["default"]
    with pytest.raises(ValidationError, match=r"routes\.default"):
        LLMConfig.model_validate(raw)


@pytest.mark.parametrize(
    ("table", "key"),
    [("models.cheap", "json"), ("models.smart", "anthropic_fallbacks"), ("providers.alpha", "x")],
)
def test_extra_keys_rejected(config_path: Path, table: str, key: str) -> None:
    raw = _raw(config_path)
    section, name = table.split(".")
    raw[section][name][key] = "object"
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        LLMConfig.model_validate(raw)


def test_extra_top_level_key_rejected(config_path: Path) -> None:
    raw = _raw(config_path)
    raw["surprise"] = {}
    with pytest.raises(ValidationError):
        LLMConfig.model_validate(raw)


def test_bad_output_mode_rejected(config_path: Path) -> None:
    raw = _raw(config_path)
    raw["models"]["cheap"]["output"] = "object"
    with pytest.raises(ValidationError):
        LLMConfig.model_validate(raw)


def test_price_cost_formula() -> None:
    price = Price(input=1.0, output=2.0, cache_read=0.1)
    # 1000 uncached input, 500 cached, 200 output.
    assert price.cost(1500, 200, 500) == pytest.approx((1000 * 1.0 + 500 * 0.1 + 200 * 2.0) / 1e6)


def test_price_cache_defaults_to_input_rate() -> None:
    price = Price(input=3.0, output=15.0)
    assert price.cost(1000, 100, 400) == pytest.approx((1000 * 3.0 + 100 * 15.0) / 1e6)
    assert price.cost(10, 0, 50) == pytest.approx(50 * 3.0 / 1e6)


def test_find_config_uses_env_override(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    target = tmp_path / "elsewhere.toml"
    monkeypatch.setenv("OUTREEL_LLM_CONFIG", str(target))
    assert find_config() == target


def test_find_config_walks_up(repo: Path) -> None:
    nested = repo / "apps" / "x"
    nested.mkdir(parents=True)
    assert find_config(nested) == repo / "config" / "llm.toml"


def test_find_config_missing(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="OUTREEL_LLM_CONFIG"):
        find_config(tmp_path / "cwd")


def test_from_toml_missing_file(tmp_path: Path) -> None:
    path = tmp_path / "nope.toml"
    with pytest.raises(ConfigError, match=f"^Config file {re.escape(str(path))} does not exist"):
        LLMConfig.from_toml(path)


def test_from_toml_syntax_error_names_file_and_line(config_path: Path) -> None:
    config_path.write_text('[routes]\ndefault = ["a"\nbroken =\n', encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        LLMConfig.from_toml(config_path)
    message = str(exc.value)
    assert message.startswith(f"Invalid config file {config_path}: TOML syntax error: ")
    assert "line" in message
    assert "\n" not in message
    assert isinstance(exc.value.__cause__, tomllib.TOMLDecodeError)


def test_from_toml_validation_errors_summarised(config_path: Path) -> None:
    text = config_path.read_text(encoding="utf-8")
    text = text.replace('output = "prompted"', 'output = "object"')
    text = text.replace('effort = "low"', 'effort = "huge"')
    config_path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        LLMConfig.from_toml(config_path)
    message = str(exc.value)
    assert message.startswith(f"Invalid config file {config_path}: 2 validation errors: ")
    assert "models.cheap.output: Input should be" in message
    assert "models.smart.effort: Input should be" in message
    assert "\n" not in message
    assert isinstance(exc.value.__cause__, ValidationError)


def test_from_toml_model_validator_error_has_no_prefix(config_path: Path) -> None:
    text = config_path.read_text(encoding="utf-8").replace('solo = ["smart"]', 'solo = ["ghost"]')
    config_path.write_text(text, encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        LLMConfig.from_toml(config_path)
    assert str(exc.value) == (
        f"Invalid config file {config_path}: "
        "1 validation error: route 'solo': unknown model 'ghost'"
    )


def test_config_error_is_a_value_error() -> None:
    assert issubclass(ConfigError, ValueError)


def test_limits_default_off(config_path: Path) -> None:
    limits = LLMConfig.from_toml(config_path).limits
    assert limits.daily_usd is None
    assert limits.tasks == {}
    assert not limits.enabled


def test_limits_parsed(config_path: Path) -> None:
    data = _raw(config_path)
    data["limits"] = {"daily_usd": 5, "tasks": {"solo": 2.5}}
    limits = LLMConfig.model_validate(data).limits
    assert limits.daily_usd == 5.0
    assert limits.tasks == {"solo": 2.5}
    assert limits.enabled


@pytest.mark.parametrize(
    "limits",
    [{"daily_usd": 0}, {"daily_usd": -1}, {"tasks": {"t": 0}}, {"monthly_usd": 9}],
)
def test_bad_limits_rejected(config_path: Path, limits: dict[str, Any]) -> None:
    data = _raw(config_path)
    data["limits"] = limits
    with pytest.raises(ValidationError):
        LLMConfig.model_validate(data)


def test_limits_need_a_ledger(config_path: Path) -> None:
    data = _raw(config_path)
    data["limits"] = {"daily_usd": 1.0}
    del data["ledger"]
    with pytest.raises(ValidationError, match=r"limits need a ledger"):
        LLMConfig.model_validate(data)


def test_task_cap_must_name_a_route(config_path: Path) -> None:
    data = _raw(config_path)
    data["limits"] = {"tasks": {"slo": 1.0}}
    with pytest.raises(ValidationError, match=r"limits.tasks: no route for 'slo'"):
        LLMConfig.model_validate(data)


def test_timeouts_default_without_the_table(config_path: Path) -> None:
    cfg = LLMConfig.from_toml(config_path)
    assert cfg.timeout("default") == cfg.timeout("solo") == cfg.timeout("no_route") == 180


def test_timeouts_per_route(config_path: Path) -> None:
    data = _raw(config_path)
    data["timeouts"] = {"request_seconds": 90, "tasks": {"solo": 30}}
    cfg = LLMConfig.model_validate(data)
    assert (cfg.timeout("default"), cfg.timeout("solo")) == (90, 30)
    data["timeouts"]["tasks"]["default"] = 45
    # A task without a route runs on the default route, so it gets that route's limit.
    assert LLMConfig.model_validate(data).timeout("no_route") == 45


@pytest.mark.parametrize(
    "timeouts",
    [
        {"request_seconds": 0},
        {"request_seconds": -1},
        {"request_seconds": float("inf")},
        {"request_seconds": float("nan")},
        {"request_seconds": "soon"},
        {"tasks": {"solo": 0}},
        {"seconds": 9},
    ],
)
def test_bad_timeouts_rejected(config_path: Path, timeouts: dict[str, Any]) -> None:
    data = _raw(config_path)
    data["timeouts"] = timeouts
    with pytest.raises(ValidationError):
        LLMConfig.model_validate(data)


def test_task_timeout_must_name_a_route(config_path: Path) -> None:
    data = _raw(config_path)
    data["timeouts"] = {"tasks": {"slo": 30}}
    with pytest.raises(ValidationError, match=r"timeouts.tasks: no route for 'slo'"):
        LLMConfig.model_validate(data)
