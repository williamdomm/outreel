"""Shared fixtures: a scratch working directory, a lead store and a fake LLM in ``tmp_path``."""

from __future__ import annotations

import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx2
import pytest
from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from outreel_agent import cli
from outreel_agent.store import LeadStore
from outreel_llm import LLM
from outreel_studio import webpage

REPO_CONFIG = Path(__file__).resolve().parents[3] / "config" / "llm.toml"

ENV_VARS = (
    "OUTREEL_AGENT_DB",
    "OUTREEL_ALLOWED_NICHES",
    "OUTREEL_LOG_LEVEL",
    "OUTREEL_LOG_FORMAT",
    "OUTREEL_SENDER_NAME",
    "OUTREEL_SENDER_ADDRESS",
    "OUTREEL_SENDER_EMAIL",
    "OUTREEL_DAILY_SEND_CAP",
    "OUTREEL_LLM_CONFIG",
    "OPENROUTER_API_KEY",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """Runs every test in an empty folder with no agent, logging, sender or LLM settings."""
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)


@pytest.fixture
def store(tmp_path: Path) -> Iterator[LeadStore]:
    """An empty lead store in a temporary file."""
    with LeadStore(tmp_path / "db" / "agent.db") as opened:
        yield opened


class FakeWeb(dict[str, httpx2.Response | Exception]):
    """Answers by URL (404 otherwise); ``seen`` lists the requested URLs."""

    def __init__(self) -> None:
        super().__init__()
        self.seen: list[str] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        """Serves one request."""
        self.seen.append(str(request.url))
        answer = self.get(str(request.url), httpx2.Response(404))
        if isinstance(answer, Exception):
            raise answer
        return answer


@pytest.fixture
def web(monkeypatch: pytest.MonkeyPatch) -> FakeWeb:
    """Serves every request of the command line's HTTP client from a table; no network."""
    fake = FakeWeb()
    monkeypatch.setattr(webpage, "_resolve", lambda host: ["93.184.215.14"])
    monkeypatch.setattr(
        cli,
        "open_client",
        lambda **kw: webpage.open_client(httpx2.MockTransport(fake.handle), **kw),
    )
    return fake


def intro(**changes: Any) -> dict[str, Any]:
    """An intro draft as a model would return it."""
    reply: dict[str, Any] = {
        "subject": "A short video for Acme Shop",
        "opening_line": "Hi Acme Shop team,",
        "sentences": [
            "Your skincare range would look great in a 20-second clip.",
            "Short product videos help shoppers see what they buy.",
        ],
    }
    reply.update(changes)
    return reply


@pytest.fixture
def make_llm(tmp_path: Path) -> Callable[..., LLM]:
    """Builds gateways on a copy of the repo config whose every call a `FunctionModel` serves.

    ``make(outputs=[...], seen=[])`` answers the n-th call with ``outputs[n]`` (the last one
    once they run out; `intro()` by default) and appends the messages it receives to
    ``seen``. The ledger lands in ``tmp_path``; no network.
    """
    config = tmp_path / "config" / "llm.toml"
    config.parent.mkdir(exist_ok=True)
    shutil.copy(REPO_CONFIG, config)

    def make(
        outputs: list[dict[str, Any]] | None = None,
        seen: list[list[ModelMessage]] | None = None,
    ) -> LLM:
        replies = outputs or [intro()]
        calls: list[int] = []

        def reply(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            if seen is not None:
                seen.append(messages)
            calls.append(len(calls))
            args = replies[min(len(calls), len(replies)) - 1]
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, args)])

        return LLM.load(config, model_override=FunctionModel(reply))

    return make
