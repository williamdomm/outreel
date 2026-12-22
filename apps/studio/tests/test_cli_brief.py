"""``outreel-studio brief`` with HTTP served by ``httpx2.MockTransport`` and a fake LLM."""

from __future__ import annotations

import json
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import Any, NoReturn

import httpx2
import pytest
from PIL import Image
from typer.testing import CliRunner

from outreel_llm import LLM, NoProviderAvailable
from outreel_studio import cli, webpage
from outreel_studio.briefgen import generate_brief
from outreel_studio.models import Product

runner = CliRunner()

URL = "https://shop.example/p/bottle"
DRAFT: dict[str, Any] = {
    "name": "Frost Bottle",
    "description": "Keeps drinks cold for 24 hours.",
    "features": ["24 h cold"],
    "price": "$24.99",
    "offer": "",
    "audience": "",
    "language": "English",
}
PAGE = """<html><head><title>Frost Bottle</title>
<meta property="og:image" content="https://cdn.example/hero.jpg"></head>
<body><p>Keeps drinks cold for 24 hours. $24.99</p>
<img src="/img/side.jpg"></body></html>"""


def _jpeg() -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (600, 800), (10, 90, 200)).save(buffer, format="JPEG")
    return buffer.getvalue()


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> None:
    """Keeps the CLI from replacing pytest's log handlers."""
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> list[httpx2.Request]:
    """Serves the page and two photos in-process; every host resolves to a public address."""
    monkeypatch.setattr(webpage, "_resolve", lambda host: ["93.184.215.14"])
    routes = {
        URL: httpx2.Response(200, html=PAGE),
        "https://cdn.example/hero.jpg": httpx2.Response(
            200, headers={"Content-Type": "image/jpeg"}, content=_jpeg()
        ),
        "https://shop.example/img/side.jpg": httpx2.Response(
            200, headers={"Content-Type": "image/jpeg"}, content=_jpeg()
        ),
    }
    seen: list[httpx2.Request] = []

    def handle(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return routes.get(str(request.url), httpx2.Response(404))

    real = webpage.open_client
    monkeypatch.setattr(
        webpage, "open_client", lambda: real(transport=httpx2.MockTransport(handle))
    )
    return seen


@pytest.fixture
def prompts(monkeypatch: pytest.MonkeyPatch, make_llm: Callable[..., LLM]) -> list[str]:
    """Serves the LLM with a fake model returning `DRAFT`; records the text it was given."""
    texts: list[str] = []
    llm = make_llm(outputs=[DRAFT])

    def fake(text: str, source: str) -> Product:
        texts.append(text)
        return generate_brief(text, source, llm)

    monkeypatch.setattr(cli, "generate_brief", fake)
    return texts


def test_brief_from_url(tmp_path: Path, requests: list[httpx2.Request], prompts: list[str]) -> None:
    out = tmp_path / "bottle"
    result = runner.invoke(cli.app, ["brief", URL, "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [
        f"Image: {out / 'img_1.jpg'}",
        f"Image: {out / 'img_2.jpg'}",
        f"Brief: {out / 'product.json'}",
    ]
    product = Product.load(out / "product.json")
    assert product.name == "Frost Bottle"
    assert product.images == ["img_1.jpg", "img_2.jpg"]
    assert "Keeps drinks cold for 24 hours. $24.99" in prompts[0]
    assert [str(r.url) for r in requests] == [
        URL,
        "https://cdn.example/hero.jpg",
        "https://shop.example/img/side.jpg",
    ]
    assert all(r.headers["User-Agent"] == "outreel" for r in requests)
    saved = json.loads((out / "product.json").read_text(encoding="utf-8"))
    assert list(saved)[:2] == ["name", "description"]


def test_brief_from_text_file(
    tmp_path: Path, prompts: list[str], caplog: pytest.LogCaptureFixture
) -> None:
    pasted = tmp_path / "pasted.txt"
    pasted.write_text("Frost Bottle keeps drinks cold.", encoding="utf-8")
    result = runner.invoke(cli.app, ["brief", str(pasted)])
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [f"Brief: {tmp_path / 'product.json'}"]
    assert Product.load(tmp_path / "product.json").images == []
    assert prompts == ["Frost Bottle keeps drinks cold."]
    assert "No product photos were saved" in caplog.text


def test_brief_url_needs_out(prompts: list[str]) -> None:
    result = runner.invoke(cli.app, ["brief", URL])
    assert result.exit_code == 2
    assert "-o/--out is required" in result.stderr
    assert prompts == []


def test_brief_refuses_to_overwrite(tmp_path: Path, prompts: list[str]) -> None:
    pasted = tmp_path / "pasted.txt"
    pasted.write_text("Frost Bottle.", encoding="utf-8")
    (tmp_path / "product.json").write_text("{}", encoding="utf-8")
    result = runner.invoke(cli.app, ["brief", str(pasted)])
    assert result.exit_code == 1
    assert "already exists; use --force" in result.stderr
    assert prompts == []

    result = runner.invoke(cli.app, ["brief", str(pasted), "--force"])
    assert result.exit_code == 0, result.output
    assert Product.load(tmp_path / "product.json").name == "Frost Bottle"


def test_brief_missing_file(tmp_path: Path, prompts: list[str]) -> None:
    result = runner.invoke(cli.app, ["brief", str(tmp_path / "nope.txt")])
    assert result.exit_code == 1
    assert "Cannot read" in result.stderr
    assert prompts == []


def test_brief_refuses_private_address(
    tmp_path: Path,
    requests: list[httpx2.Request],
    prompts: list[str],
) -> None:
    result = runner.invoke(cli.app, ["brief", "http://127.0.0.1:8080/admin", "-o", str(tmp_path)])
    assert result.exit_code == 1
    assert "only public pages are fetched" in result.stderr
    assert requests == []
    assert prompts == []


def test_brief_llm_failure_saves_nothing(
    tmp_path: Path, requests: list[httpx2.Request], monkeypatch: pytest.MonkeyPatch
) -> None:
    def no_provider(text: str, source: str) -> NoReturn:
        raise NoProviderAvailable("No model for task 'product_brief' has an API key.")

    monkeypatch.setattr(cli, "generate_brief", no_provider)
    out = tmp_path / "bottle"
    result = runner.invoke(cli.app, ["brief", URL, "-o", str(out)])
    assert result.exit_code == 1
    assert "has an API key" in result.stderr
    assert [str(r.url) for r in requests] == [URL]
    assert not out.exists()


def test_brief_refuses_to_replace_photos(
    tmp_path: Path, requests: list[httpx2.Request], prompts: list[str]
) -> None:
    out = tmp_path / "bottle"
    out.mkdir()
    own = out / "img_1.jpg"
    own.write_bytes(b"my own photo")
    result = runner.invoke(cli.app, ["brief", URL, "-o", str(out)])
    assert result.exit_code == 1
    assert "already has img_1.jpg" in result.stderr
    assert "--force" in result.stderr
    assert requests == []
    assert prompts == []
    assert own.read_bytes() == b"my own photo"

    result = runner.invoke(cli.app, ["brief", URL, "-o", str(out), "--force"])
    assert result.exit_code == 0, result.output
    assert own.read_bytes() == _jpeg()
