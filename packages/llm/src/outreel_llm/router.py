"""Route each task to an ordered list of models; fall back down the list when a provider fails."""

from __future__ import annotations

import json
import os
import re
import sys
import tomllib
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv

from .providers import Provider, make_provider, schema_hint
from .types import Completion, ModelConfig, Price, ProviderConfig, ProviderError

CONFIG_ENV = "OUTREEL_LLM_CONFIG"
CONFIG_NAME = Path("config") / "llm.toml"


class NoProviderAvailable(RuntimeError):
    pass


def find_config(start: Path | None = None) -> Path:
    if os.environ.get(CONFIG_ENV):
        return Path(os.environ[CONFIG_ENV])
    here = (start or Path.cwd()).resolve()
    for folder in (here, *here.parents):
        if (folder / CONFIG_NAME).exists():
            return folder / CONFIG_NAME
    raise FileNotFoundError(f"Could not find {CONFIG_NAME} above {here}; set {CONFIG_ENV}.")


def _parse_json(text: str) -> dict:
    text = text.strip()
    fenced = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fenced:
        text = fenced.group(1).strip()
    if not text.startswith("{"):
        start, end = text.find("{"), text.rfind("}")
        if start == -1 or end <= start:
            raise ValueError("no JSON object in the reply")
        text = text[start:end + 1]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("the reply is JSON but not an object")
    return data


def _check(data: dict, schema: dict) -> None:
    """Light check of the top-level shape: required keys present and of the right JSON type."""
    types = {"string": str, "integer": int, "number": (int, float), "array": list, "object": dict, "boolean": bool}
    for key in schema.get("required", []):
        if key not in data:
            raise ValueError(f"missing key {key!r}")
        want = schema.get("properties", {}).get(key, {}).get("type")
        if want in types and not isinstance(data[key], types[want]):
            raise ValueError(f"key {key!r} should be {want}")


class LLM:
    def __init__(self, providers: dict[str, Provider], models: dict[str, ModelConfig],
                 routes: dict[str, list[str]], ledger: Path | None, verbose: bool = True):
        self.providers, self.models, self.routes, self.ledger, self.verbose = providers, models, routes, ledger, verbose

    # ---------- setup ----------

    @classmethod
    def load(cls, path: Path | None = None, verbose: bool = True) -> "LLM":
        path = path or find_config()
        root = path.parent.parent
        load_dotenv(root / ".env")
        load_dotenv()  # also a .env in the working directory, if any
        raw = tomllib.loads(path.read_text(encoding="utf-8"))

        providers = {
            name: make_provider(ProviderConfig(name=name, **cfg)) for name, cfg in raw.get("providers", {}).items()
        }
        models = {}
        for name, cfg in raw.get("models", {}).items():
            cfg = dict(cfg)
            price = Price(**cfg.pop("price", {}))
            if cfg["provider"] not in providers:
                raise ValueError(f"Model {name}: unknown provider {cfg['provider']!r}")
            models[name] = ModelConfig(name=name, price=price, **cfg)
        routes = {task: list(chain) for task, chain in raw.get("routes", {}).items()}
        for task, chain in routes.items():
            for m in chain:
                if m not in models:
                    raise ValueError(f"Route {task}: unknown model {m!r}")
        if "default" not in routes:
            raise ValueError("config needs a routes.default entry")

        ledger_path = raw.get("ledger", {}).get("path")
        ledger = (root / ledger_path) if ledger_path else None
        return cls(providers, models, routes, ledger, verbose)

    def chain(self, task: str) -> list[ModelConfig]:
        names = self.routes.get(task) or self.routes["default"]
        return [self.models[n] for n in names]

    # ---------- calls ----------

    def complete(self, task: str, system: str, user: str, schema: dict | None = None,
                 max_tokens: int | None = None) -> Completion:
        errors: list[str] = []
        tried = 0
        for model in self.chain(task):
            provider = self.providers[model.provider]
            if not provider.available:
                errors.append(f"{model.name}: no key in ${provider.cfg.api_key_env}")
                continue
            tried += 1
            sys_prompt = system
            if schema is not None and not (provider.cfg.kind == "anthropic" or model.json == "schema"):
                sys_prompt = f"{system}\n\n{schema_hint(schema)}"
            try:
                result = provider.complete(model, task, sys_prompt, user, schema, max_tokens)
            except ProviderError as e:
                errors.append(str(e))
                self._say(f"[llm] {task}: {model.name} failed, trying the next model. ({e})")
                continue
            self._record(result)
            return result
        if tried == 0:
            raise NoProviderAvailable(
                f"No API key set for any model routed to {task!r}. Add a key to .env:\n  " + "\n  ".join(errors)
            )
        raise ProviderError(f"Every model for {task!r} failed:\n  " + "\n  ".join(errors))

    def json(self, task: str, system: str, user: str, schema: dict, max_tokens: int | None = None,
             retries: int = 1) -> dict:
        """Ask for a JSON object; re-ask once if the reply does not parse or misses required keys."""
        last_error = ""
        for attempt in range(retries + 1):
            prompt = user if attempt == 0 else (
                f"{user}\n\nYour previous reply was not valid ({last_error}). Return only the JSON object."
            )
            result = self.complete(task, system, prompt, schema, max_tokens)
            try:
                data = _parse_json(result.text)
                _check(data, schema)
                return data
            except (ValueError, json.JSONDecodeError) as e:
                last_error = str(e)
                self._say(f"[llm] {task}: {result.model} returned invalid JSON ({e}).")
        raise ProviderError(f"{task}: no valid JSON after {retries + 1} attempts ({last_error})")

    # ---------- bookkeeping ----------

    def _record(self, c: Completion) -> None:
        self._say(f"[llm] {c.task}: {c.model} {c.input_tokens}+{c.output_tokens} tok, ${c.cost_usd:.5f}, {c.seconds:.1f}s")
        if not self.ledger:
            return
        self.ledger.parent.mkdir(parents=True, exist_ok=True)
        row = {k: v for k, v in asdict(c).items() if k != "text"}
        row["at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        with self.ledger.open("a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")

    def _say(self, msg: str) -> None:
        if self.verbose:
            print(msg, file=sys.stderr)
