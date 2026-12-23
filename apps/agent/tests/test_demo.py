"""``outreel-agent demo``: brief, photos and script for review, then the render."""

from __future__ import annotations

import json
from collections.abc import Callable
from io import BytesIO
from pathlib import Path
from typing import TYPE_CHECKING, Any

import httpx2
import pytest
from PIL import Image
from typer.testing import CliRunner, Result

from outreel_agent import cli, demo
from outreel_agent.demo import DemoError, build_brief
from outreel_agent.drafts import Message, Sender
from outreel_agent.leads import LeadInput, LeadState, SiteData, SiteProduct
from outreel_agent.store import LeadRecord, LeadStore
from outreel_llm import LLM, LLMError
from outreel_llm.ledger import read
from outreel_studio import ffmpeg, tts
from outreel_studio.models import Product, Script
from outreel_studio.scriptgen import generate_script

if TYPE_CHECKING:
    from .conftest import FakeWeb

runner = CliRunner()

SITE = SiteData(
    url="https://acme.example/",
    title="Acme",
    description="Gear for hikers.",
    image_urls=["https://acme.example/page.jpg"],
    products=[
        SiteProduct(
            name="Frost Bottle",
            price="24.99 USD",
            description="Cold for 24 hours.",
            image_urls=["https://acme.example/a.jpg", "https://acme.example/b.jpg"],
        ),
        SiteProduct(name="Trail Mug"),
    ],
)
SCRIPT = {
    "title": "Bottle",
    "scenes": [{"text": "Cold all day", "image": 0, "headline": "Ice"}],
    "caption": "Meet it.",
    "hashtags": ["bottle"],
}


def photo() -> httpx2.Response:
    buffer = BytesIO()
    Image.new("RGB", (600, 600), "#d0402b").save(buffer, format="JPEG")
    return httpx2.Response(200, content=buffer.getvalue(), headers={"Content-Type": "image/jpeg"})


@pytest.fixture(autouse=True)
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: None)
    monkeypatch.setenv("OUTREEL_CACHE_DIR", str(tmp_path / "cache"))


@pytest.fixture
def db(tmp_path: Path, web: FakeWeb) -> Path:
    """Lead 1 qualified and scored, lead 2 new; the photos can be downloaded."""
    path = tmp_path / "store" / "agent.db"
    with LeadStore(path) as store:
        store.add_many(
            LeadInput(name=name, website=f"{name.lower()}.example") for name in ("Acme", "Bolt")
        )
        store.enrich(1, SITE)
        store.transition(1, LeadState.QUALIFIED)
        store.save_score(1, score=80, reason="Good.", product="Frost Bottle")
    for name in ("a", "b", "page"):
        web[f"https://acme.example/{name}.jpg"] = photo()
    return path


@pytest.fixture
def folder(db: Path) -> Path:
    return db.parent / "demos" / "acme.example"


@pytest.fixture
def briefs(monkeypatch: pytest.MonkeyPatch, make_llm: Callable[..., LLM]) -> list[Product]:
    """Writes scripts with a fake LLM; records the briefs it gets."""
    llm = make_llm([SCRIPT])
    seen: list[Product] = []

    def fake(product: Product, _llm: LLM | None = None, *, reference: str) -> Script:
        seen.append(product)
        return generate_script(product, llm, reference=reference)

    monkeypatch.setattr(demo, "generate_script", fake)
    return seen


def _run(db: Path, *args: str) -> Result:
    return runner.invoke(cli.app, ["--db", str(db), *args])


def _state(db: Path) -> LeadState:
    with LeadStore(db) as store:
        return store.get(1).state


def test_prepare_writes_files_and_stops_for_review(
    db: Path,
    folder: Path,
    briefs: list[Product],
    web: FakeWeb,
    monkeypatch: pytest.MonkeyPatch,
    make_llm: Callable[..., LLM],
) -> None:
    def no_render(*_args: object, **_kw: object) -> Path:
        raise AssertionError("must not render before review")

    monkeypatch.setattr(demo, "render", no_render)
    result = _run(db, "demo", "1")
    assert result.exit_code == 0, result.output
    assert result.stdout.splitlines() == [
        f"Brief: {folder / 'product.json'}",
        f"Script: {folder / 'script.json'}",
        "Review both files, then: outreel-agent demo 1 --render",
    ]
    ledger = make_llm().ledger_path
    assert ledger is not None
    assert [(row.task, row.reference) for row in read(ledger)] == [("video_script", "lead:1")]
    brief = Product.load(folder / "product.json")
    assert (brief.name, brief.description, brief.price) == (
        "Frost Bottle",
        "Cold for 24 hours.",
        "24.99 USD",
    )
    assert brief.images == ["img_1.jpg", "img_2.jpg"]
    assert Script.load(folder / "script.json").scenes[0].text == "Cold all day"
    assert web.seen[0] == "https://acme.example/robots.txt"
    assert _state(db) is LeadState.QUALIFIED

    again = _run(db, "demo", "1")
    assert again.exit_code == 1
    assert "already exists; review it and use --render" in again.stderr
    assert len(briefs) == 1
    assert _run(db, "demo", "1", "--product", "Trail Mug").exit_code == 1
    assert _run(db, "demo", "1", "--product", "Trail Mug", "--force").exit_code == 0
    assert Product.load(folder / "product.json").name == "Trail Mug"


def test_no_photos_lets_the_operator_add_them(
    db: Path, folder: Path, briefs: list[Product], web: FakeWeb
) -> None:
    web["https://acme.example/robots.txt"] = httpx2.Response(200, text="User-agent: *\nDisallow: /")
    failed = _run(db, "demo", "1")
    assert failed.exit_code == 1
    assert "No usable photos; add some to" in failed.stderr
    assert briefs == []
    (folder / "mine.jpg").write_bytes(photo().content)
    brief = json.loads((folder / "product.json").read_text(encoding="utf-8"))
    brief["images"] = ["mine.jpg"]
    (folder / "product.json").write_text(json.dumps(brief), encoding="utf-8")
    assert _run(db, "demo", "1").exit_code == 0
    assert briefs[0].images == ["mine.jpg"]


def test_failed_script_can_be_retried_without_downloading_again(
    db: Path, briefs: list[Product], web: FakeWeb, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_args: object, **_kw: object) -> Script:
        raise LLMError("no model answered")

    with monkeypatch.context() as patch:
        patch.setattr(demo, "generate_script", broken)
        failed = _run(db, "demo", "1")
    assert (failed.exit_code, failed.stderr.splitlines()[-1]) == (1, "no model answered")
    requests = len(web.seen)
    assert _run(db, "demo", "1").exit_code == 0
    assert len(web.seen) == requests


async def fake_speak(text: str, voice: str, rate: str, mp3: Path) -> list[tuple[str, float, float]]:
    """Stands in for Edge TTS: a tone and evenly spaced words."""
    words = text.split()
    ffmpeg.run(["-f", "lavfi", "-i", f"sine=duration={len(words) * 0.3:.1f}", str(mp3)])
    return [(word, i * 0.3, (i + 1) * 0.3) for i, word in enumerate(words)]


@pytest.mark.render
def test_render_moves_the_lead_and_draft_uses_the_demo(
    db: Path, folder: Path, briefs: list[Product], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tts, "_speak", fake_speak)
    early = _run(db, "demo", "1", "--render")
    assert early.exit_code == 1
    assert "run the command without --render first" in early.stderr
    _run(db, "demo", "1")
    result = _run(db, "demo", "1", "--render")
    assert result.exit_code == 0, result.output
    video = folder / "video.mp4"
    assert result.stdout.splitlines()[0] == f"Video: {video}"
    assert video.is_file()
    assert folder.joinpath("video.srt").is_file()
    assert _state(db) is LeadState.DEMOED
    with LeadStore(db) as store:
        assert store.history(1)[-1].note == "demo rendered: Frost Bottle"

    used: list[Path | None] = []

    def fake_draft(
        lead: LeadRecord, sender: Sender, path: Path | None = None, **_kw: object
    ) -> Message:
        used.append(path)
        return Message(subject="s", body="b")

    monkeypatch.setattr(cli, "draft_intro", fake_draft)
    monkeypatch.setenv("OUTREEL_SENDER_NAME", "Demo Studio")
    monkeypatch.setenv("OUTREEL_SENDER_ADDRESS", "1 Example Street, Exampletown")
    kept = video.rename(folder / "moved.mp4")
    missing = _run(db, "draft", "1")
    assert missing.exit_code == 1
    assert "is missing" in missing.stderr
    assert used == []
    kept.rename(video)
    assert _run(db, "draft", "1").exit_code == 0
    assert used == [video]
    with LeadStore(db) as store:
        assert store.drafts()[0].demo_path == str(video)


def test_rendering_again_replaces_the_demo(
    db: Path, folder: Path, briefs: list[Product], monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[Any] = []

    def fake_render(
        script: Script, images: list[Path], out: Path, *, label: str, **_kw: object
    ) -> Path:
        calls.append((script.title, label))
        return out

    monkeypatch.setattr(demo, "render", fake_render)
    _run(db, "demo", "1")
    assert _run(db, "demo", "1", "--render").exit_code == 0
    path = folder / "product.json"
    Product.load(path).model_copy(update={"ai_label": "AI-generated"}).save(path)
    assert _run(db, "demo", "1", "--render").exit_code == 0
    assert calls == [("Bottle", ""), ("Bottle", "AI-generated")]
    with LeadStore(db) as store:
        assert len(store.history(1)) == 4

    def failing(*_args: object, **_kw: object) -> Path:
        raise RuntimeError("ffmpeg failed (1)")

    monkeypatch.setattr(demo, "render", failing)
    failed = _run(db, "demo", "1", "--render")
    assert (failed.exit_code, failed.stderr.splitlines()[-1]) == (
        1,
        "Render failed: ffmpeg failed (1)",
    )


def test_refusals_before_any_work(db: Path, briefs: list[Product], web: FakeWeb) -> None:
    assert "only qualified leads get a demo" in _run(db, "demo", "2").stderr
    assert "No lead with id 9." in _run(db, "demo", "9").stderr
    assert _run(db, "demo", "1", "--render", "--force").exit_code == 2
    with LeadStore(db) as store:
        store.suppress("acme.example")
    assert "it must not be contacted" in _run(db, "demo", "1").stderr
    assert (briefs, web.seen) == ([], [])


def test_unscored_lead_needs_a_product(db: Path, briefs: list[Product]) -> None:
    with LeadStore(db) as store:
        store.enrich(2, SITE)
        store.transition(2, LeadState.QUALIFIED)
    assert "run `outreel-agent score 2`" in _run(db, "demo", "2").stderr
    assert _run(db, "demo", "2", "--product", "trail mug").exit_code == 0


def test_build_brief_uses_only_stored_data(db: Path) -> None:
    with LeadStore(db) as store:
        lead = store.get(1)
    brief, urls = build_brief(lead, SITE, "Trail Mug")
    assert brief.description == "Trail Mug, sold by Acme. About the shop: Gear for hikers."
    assert (brief.price, brief.features) == ("", [])
    assert urls == ["https://acme.example/page.jpg"]
    with pytest.raises(DemoError, match="exact name of one of the listed"):
        build_brief(lead, SITE, "Gold Bottle")
    with pytest.raises(DemoError, match="--product"):
        build_brief(lead, SITE, "")
