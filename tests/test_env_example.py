"""``.env.example`` documents every variable the packages read, and nothing else."""

from __future__ import annotations

import importlib
import pkgutil
import re
import tomllib
from pathlib import Path

import pytest
from dotenv import dotenv_values
from pydantic_settings import BaseSettings

ROOT = Path(__file__).resolve().parents[1]
EXAMPLE = ROOT / ".env.example"
PACKAGES = ("outreel_llm", "outreel_studio", "outreel_agent", "outreel_web")


def _settings_classes() -> list[type[BaseSettings]]:
    """Every settings class defined in any module of the packages."""
    found: dict[str, type[BaseSettings]] = {}
    for package in PACKAGES:
        root = importlib.import_module(package)
        for info in pkgutil.walk_packages(root.__path__, f"{package}."):
            module = importlib.import_module(info.name)
            for value in vars(module).values():
                if (
                    isinstance(value, type)
                    and issubclass(value, BaseSettings)
                    and value.__module__ == info.name
                ):
                    found[f"{info.name}.{value.__name__}"] = value
    return list(found.values())


def _settings_variables() -> set[str]:
    return {
        f"{cls.model_config.get('env_prefix', '')}{name}".upper()
        for cls in _settings_classes()
        for name in cls.model_fields
    }


def _key_variables() -> set[str]:
    config = tomllib.loads((ROOT / "config" / "llm.toml").read_text(encoding="utf-8"))
    return {provider["api_key_env"] for provider in config["providers"].values()}


def _documented() -> list[str]:
    """Variables in the example, set (``NAME=``) or commented out (``# NAME=``)."""
    text = EXAMPLE.read_text(encoding="utf-8")
    return re.findall(r"^(?:# ?)?([A-Z][A-Z0-9_]*)=", text, re.MULTILINE)


def test_every_package_has_settings() -> None:
    packages = {cls.__module__.split(".")[0] for cls in _settings_classes()}
    assert packages == set(PACKAGES)


def test_example_documents_exactly_the_variables_read() -> None:
    documented = _documented()
    assert len(documented) == len(set(documented)), "a variable is listed twice"
    read = _settings_variables() | _key_variables()
    assert read - set(documented) == set(), "missing from .env.example"
    assert set(documented) - read == set(), "in .env.example but read by nothing"


def test_copied_example_changes_no_default(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    active = dotenv_values(EXAMPLE)
    assert set(active) == _key_variables(), "only the API keys are active lines"
    assert not any(active.values()), "the example must not hold a key"
    for name in _settings_variables():
        monkeypatch.delenv(name, raising=False)
    monkeypatch.chdir(tmp_path)
    before = [cls() for cls in _settings_classes()]
    (tmp_path / ".env").write_bytes(EXAMPLE.read_bytes())
    assert [cls() for cls in _settings_classes()] == before
