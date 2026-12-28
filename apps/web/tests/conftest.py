"""Shared fixtures: an app on temporary folders, without keys or network."""

from __future__ import annotations

import time
from collections.abc import Iterator
from io import BytesIO
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient
from PIL import Image

from outreel_web.app import create_app
from outreel_web.jobs import Job
from outreel_web.settings import WebSettings
from outreel_web.web import Services

ENV_VARS = (
    "OUTREEL_AGENT_DB",
    "OUTREEL_ALLOWED_NICHES",
    "OUTREEL_DAILY_SEND_CAP",
    "OUTREEL_FONTS_DIR",
    "OUTREEL_LLM_CONFIG",
    "OUTREEL_LOG_FORMAT",
    "OUTREEL_LOG_LEVEL",
    "OUTREEL_PROJECTS_DIR",
    "OUTREEL_SENDER_ADDRESS",
    "OUTREEL_SENDER_EMAIL",
    "OUTREEL_SENDER_NAME",
    "OUTREEL_SUBTITLE_FONT",
    "OPENROUTER_API_KEY",
    "ANTHROPIC_API_KEY",
    "DEEPSEEK_API_KEY",
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """Runs every test in an empty folder without settings; returns the folder."""
    for var in ENV_VARS:
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("OUTREEL_CACHE_DIR", str(tmp_path / "cache"))
    work = tmp_path / "cwd"
    work.mkdir()
    monkeypatch.chdir(work)
    return work


class Browser(TestClient):
    """A client that behaves like the operator's browser."""

    @property
    def services(self) -> Services:
        """The running app's services."""
        found: Services = self.app.state.services  # type: ignore[attr-defined]
        return found

    def submit(self, url: str, /, **data: object) -> httpx2.Response:
        """Submits a form and follows the redirect."""
        return self.post(url, data=data)

    def finish(self, key: str) -> Job:
        """Waits for the newest job of a key."""
        for _ in range(600):
            job = self.services.jobs.latest(key)
            if job is not None and not job.active:
                return job
            time.sleep(0.05)
        raise AssertionError(f"job {key} did not finish")


@pytest.fixture
def browser(tmp_path: Path) -> Iterator[Browser]:
    """The app, in English."""
    app = create_app(WebSettings(projects_dir=tmp_path / "projects"))
    with Browser(app, base_url="http://localhost", headers={"accept-language": "en"}) as client:
        yield client


@pytest.fixture
def photo() -> bytes:
    """A usable product photo."""
    data = BytesIO()
    Image.new("RGB", (900, 900), (200, 60, 40)).save(data, "JPEG")
    return data.getvalue()
