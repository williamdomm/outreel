"""Making a video from the browser: photos, script, preview, render, files."""

from __future__ import annotations

import threading
import zipfile
from io import BytesIO
from pathlib import Path

import httpx2
import pytest
from apps.web.tests.conftest import Browser

from outreel_llm import LLMError
from outreel_studio import ffmpeg, webpage
from outreel_studio.models import Product, Script
from outreel_studio.platforms import Platform
from outreel_studio.tts import VoiceoverError
from outreel_web import projects
from outreel_web.projects import Options

URL = "/videos/cold-bottle"


@pytest.fixture
def folder(browser: Browser, photo: bytes) -> Path:
    """A video with two photos and a script; returns its folder."""
    files = [("photos", ("a.jpg", photo)), ("photos", ("b.jpg", photo))]
    data = {"name": "Cold bottle", "description": "Keeps water cold.", "price": "$20"}
    answer = browser.post("/videos", data=data, files=files)
    assert answer.url.path == URL
    assert "Video created." in answer.text
    browser.submit(f"{URL}/script/new")
    return browser.services.projects.root / "cold-bottle"


def script_form(**changes: object) -> dict[str, object]:
    return {
        "text": ["Hello there.", "Buy it."],
        "headline": ["HELLO", ""],
        "image": ["1", "0"],
        "voice": "vi-VN-HoaiMyNeural",
        "rate": "+8%",
        "caption": "Nice",
        "hashtags": "#cold, bottle",
        "platform": "shorts",
        "ai_label": "Made with AI",
        "logo_corner": "bottom-left",
        **changes,
    }


@pytest.fixture
def rendered(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, object]]:
    """Replaces the renderer; returns the options of each render."""
    calls: list[dict[str, object]] = []

    def fake(script: Script, images: list[Path], out: Path, **options: object) -> None:
        calls.append(options)
        for path in (out, out.with_suffix(".srt"), out.with_suffix(".cover.jpg")):
            path.write_bytes(b"0123456789")

    monkeypatch.setattr(projects, "render", fake)
    monkeypatch.setattr(ffmpeg, "video_info", lambda path: None)
    return calls


def test_starter_script_uses_the_operators_words(browser: Browser, folder: Path) -> None:
    script = Script.load(folder / "script.json")
    assert [scene.text for scene in script.scenes] == ["Keeps water cold.", "Giá $20."]
    assert "Keeps water cold." in browser.get(URL).text


def test_save_script_and_look(browser: Browser, folder: Path, photo: bytes) -> None:
    files = {"logo": ("my logo.jpg", photo)}
    answer = browser.post(f"{URL}/script", data=script_form(), files=files)
    assert "Saved." in answer.text
    script, product = Script.load(folder / "script.json"), Product.load(folder / "product.json")
    assert [(s.text, s.headline, s.image) for s in script.scenes] == [
        ("Hello there.", "HELLO", 1),
        ("Buy it.", "", 0),
    ]
    assert script.hashtags == ["cold", "bottle"]
    assert product.ai_label == "Made with AI"
    assert product.logo
    assert (folder / product.logo).is_file()
    project = browser.services.projects.get("cold-bottle")
    assert project is not None
    assert project.options().platform is Platform.SHORTS
    page = browser.get(URL).text
    assert '<option value="shorts" data-limit="60" selected>' in page
    assert '<option value="youtube" data-limit="600" >' in page
    browser.submit(f"{URL}/script", **script_form(remove_logo="true"))
    assert not Product.load(folder / "product.json").logo


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"text": ["Only one"]}, "not sent completely"),
        ({"text": ["Hi", "  "]}, "Every scene needs a text"),
        ({"voice": "a b"}, "missing or not valid"),
        ({"image": ["7", "0"], "then": "render"}, "image"),
    ],
)
def test_bad_scripts_are_refused(
    browser: Browser, folder: Path, change: dict[str, object], message: str
) -> None:
    answer = browser.post(
        f"{URL}/script", data=script_form(**change), headers={"referer": f"http://localhost{URL}"}
    )
    assert answer.url.path == URL
    assert 'class="notice error"' in answer.text
    assert message in answer.text


def test_render_download_and_outdated_hint(
    browser: Browser, folder: Path, rendered: list[dict[str, object]]
) -> None:
    form = script_form(then="render")
    browser.submit(f"{URL}/script", **form)
    job = browser.finish("video:cold-bottle")
    assert job.error is None
    assert rendered[0]["label"] == "Made with AI"
    page = browser.get(URL).text
    assert "Nice" in page
    assert "You changed something" not in page
    video = browser.get(f"{URL}/files/video.mp4?download=1")
    assert video.content == b"0123456789"
    assert 'filename="cold-bottle.mp4"' in video.headers["content-disposition"]
    part = browser.get(f"{URL}/files/video.mp4", headers={"range": "bytes=2-4"})
    assert (part.status_code, part.content) == (206, b"234")  # players seek with ranges
    done = browser.get(f"/jobs/{job.id}")
    assert done.headers["x-outreel-next"] == f"{URL}#result"
    browser.submit(f"{URL}/script", **script_form(caption="Other"))
    assert "You changed something" in browser.get(URL).text


def test_preview_is_drawn(browser: Browser, folder: Path) -> None:
    browser.submit(f"{URL}/script", **script_form(then="preview"))
    assert browser.finish("video:cold-bottle").error is None
    assert (folder / "preview.jpg").is_file()
    assert "preview.jpg" in browser.get(URL).text


def test_a_failed_render_is_explained(
    browser: Browser, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("ffmpeg said <no>")

    monkeypatch.setattr(projects, "render", fail)
    browser.submit(f"{URL}/script", **script_form(then="render"))
    browser.finish("video:cold-bottle")
    assert "ffmpeg said &lt;no&gt;" in browser.get(URL).text


def test_photos_can_be_added_and_removed(browser: Browser, folder: Path, photo: bytes) -> None:
    browser.post(f"{URL}/photos", files={"photos": ("c.jpg", photo)})
    assert len(Product.load(folder / "product.json").images) == 3
    browser.submit(f"{URL}/script", **script_form(image=["2", "0"]))
    browser.submit(f"{URL}/photos/0/remove")
    assert len(Product.load(folder / "product.json").images) == 2
    scenes = Script.load(folder / "script.json").scenes
    assert all(scene.image < 2 for scene in scenes)
    answer = browser.post(f"{URL}/photos", files={"photos": ("x.jpg", b"not a picture")})
    assert 'class="notice error"' in answer.text
    assert len(Product.load(folder / "product.json").images) == 2


@pytest.mark.parametrize("name", ["../secret.txt", "..\\secret.txt", "evil.svg", "evil.html"])
def test_uploads_cannot_choose_their_path_or_type(
    browser: Browser, folder: Path, photo: bytes, name: str
) -> None:
    before = {p for p in folder.parent.rglob("*") if p.is_file()}
    browser.post(f"{URL}/photos", files={"photos": (name, photo)})
    assert {p for p in folder.parent.rglob("*") if p.is_file()} == before


@pytest.mark.parametrize("name", ["none.jpg", ".hidden", "..%2F..%2Fagent.db", "%2Fetc%2Fpasswd"])
def test_only_project_files_are_served(browser: Browser, folder: Path, name: str) -> None:
    (folder / ".hidden").write_text("x")
    assert browser.get(f"{URL}/files/{name}").status_code == 404


def test_product_details(browser: Browser, folder: Path) -> None:
    data = {"name": "Cold bottle", "description": "New", "features": "a\r\n\r\nb"}
    browser.submit(f"{URL}/product", **data, language="English", target_seconds="20")
    product = Product.load(folder / "product.json")
    assert (product.description, product.features) == ("New", ["a", "b"])
    assert product.images  # untouched by the form
    refused = browser.submit(f"{URL}/product", name=" ", description="x")
    assert 'class="notice error"' in refused.text


def test_delete_moves_to_the_trash(browser: Browser, folder: Path) -> None:
    answer = browser.submit(f"{URL}/discard")
    assert "Moved to the trash." in answer.text
    assert not folder.exists()
    assert browser.get(URL).status_code == 404
    assert "/videos/trash" in browser.get("/videos").text
    assert "Cold bottle" in browser.get("/videos/trash").text


def test_a_deleted_video_can_be_restored(browser: Browser, folder: Path) -> None:
    script = (folder / "script.json").read_text()
    browser.submit(f"{URL}/discard")
    browser.submit("/videos", name="Cold bottle", description="Another one")
    [entry] = [item.entry for item in browser.services.projects.trashed()]
    answer = browser.submit("/videos/trash/restore", entry=entry)
    assert answer.url.path == f"{URL}-2"  # the name was taken meanwhile
    assert (folder.parent / "cold-bottle-2" / "script.json").read_text() == script
    assert "The trash is empty." in browser.get("/videos/trash").text
    for bad in (entry, "..", "../cold-bottle", ".trash"):
        assert 'class="notice error"' in browser.submit("/videos/trash/restore", entry=bad).text


def test_a_broken_project_does_not_break_the_list(browser: Browser, folder: Path) -> None:
    (folder / "product.json").write_text("{")
    assert "Cannot be read" in browser.get("/videos").text
    assert browser.get(URL).status_code == 422


def test_write_with_ai(browser: Browser, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    def fake(product: Product, **options: object) -> Script:
        return Script.model_validate({"title": "x", "scenes": [{"text": "From AI", "image": 0}]})

    monkeypatch.setattr(projects, "generate_script", fake)
    browser.submit(f"{URL}/script/new", with_ai="true")
    assert browser.finish("video:cold-bottle").error is None
    assert "From AI" in browser.get(URL).text

    def fail(product: Product, **options: object) -> Script:
        raise LLMError("quota is used up")

    monkeypatch.setattr(projects, "generate_script", fail)
    browser.submit(f"{URL}/script/new", with_ai="true")
    browser.finish("video:cold-bottle")
    assert "quota is used up" in browser.get(URL).text
    assert "From AI" in (folder / "script.json").read_text("utf-8")


PAGE = """<html><head><script type="application/ld+json">
{"@type": "Product", "name": "Tea pot", "description": "Glass pot.",
 "image": "https://shop.example/pot.jpg", "offers": {"price": "12", "priceCurrency": "USD"}}
</script></head><body><h1>Tea pot</h1></body></html>"""


def test_video_from_a_link(browser: Browser, photo: bytes, monkeypatch: pytest.MonkeyPatch) -> None:
    def answer(request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/pot.jpg":
            return httpx2.Response(200, content=photo, headers={"content-type": "image/jpeg"})
        if request.url.path == "/empty":
            return httpx2.Response(200, html="<html><body></body></html>")
        return httpx2.Response(200, html=PAGE)

    real = webpage.open_client
    monkeypatch.setattr(webpage, "_resolve", lambda host: ["93.184.215.14"])
    monkeypatch.setattr(
        webpage,
        "open_client",
        lambda *args, **options: real(httpx2.MockTransport(answer), **options),
    )
    browser.submit("/videos/from-link", url="shop.example/pot")
    job = browser.finish("new")
    assert job.error is None
    page = browser.get(job.back).text
    assert "Tea pot" in page
    assert "Glass pot." in page
    browser.submit("/videos/from-link", url="shop.example/empty")
    assert browser.finish("new").error is not None
    assert len(browser.services.projects.cards()) == 1  # nothing half-made is left


def test_music(browser: Browser, folder: Path) -> None:
    answer = browser.post(
        f"{URL}/script",
        data=script_form(),
        files={"music": ("song.mp3", BytesIO(b"no music"))},
        headers={"referer": f"http://localhost{URL}"},
    )
    assert 'class="notice error"' in answer.text


def test_copy_keeps_the_work_but_not_the_result(
    browser: Browser, folder: Path, photo: bytes, rendered: list[dict[str, object]]
) -> None:
    files = {"logo": ("logo.jpg", photo)}
    browser.post(f"{URL}/script", data=script_form(then="render"), files=files)
    browser.finish("video:cold-bottle")
    answer = browser.submit(f"{URL}/copy")
    assert answer.url.path == "/videos/cold-bottle-copy"
    copied = folder.parent / "cold-bottle-copy"
    product = Product.load(copied / "product.json")
    assert product.name == "Cold bottle (copy)"
    assert all((copied / name).is_file() for name in [*product.images, product.logo])
    assert (copied / "script.json").read_text() == (folder / "script.json").read_text()
    assert (copied / "options.json").read_text() == (folder / "options.json").read_text()
    assert not (copied / "video.mp4").exists()
    assert (folder / "video.mp4").is_file()


def test_everything_in_one_zip(
    browser: Browser, folder: Path, rendered: list[dict[str, object]]
) -> None:
    assert "all.zip" not in browser.get(URL).text
    assert browser.get(f"{URL}/all.zip").status_code == 400
    browser.submit(f"{URL}/script", **script_form(then="render"))
    browser.finish("video:cold-bottle")
    assert "all.zip" in browser.get(URL).text
    with zipfile.ZipFile(BytesIO(browser.get(f"{URL}/all.zip").content)) as archive:
        names = {f"cold-bottle{end}" for end in (".mp4", ".srt", ".cover.jpg", ".txt")}
        assert set(archive.namelist()) == names
        assert archive.read("cold-bottle.mp4") == b"0123456789"


def test_the_current_logo_and_music_are_shown(browser: Browser, folder: Path, photo: bytes) -> None:
    assert 'class="current"' not in browser.get(URL).text
    browser.post(f"{URL}/script", data=script_form(), files={"logo": ("logo.jpg", photo)})
    project = browser.services.projects.get("cold-bottle")
    assert project is not None
    (folder / "music.mp3").write_bytes(b"song")
    project.save_options(Options(music="music.mp3"))
    page = browser.get(URL).text
    logo = Product.load(folder / "product.json").logo
    for name in (logo, "music.mp3"):
        assert f'src="{URL}/files/{name}?v=' in page
        assert browser.get(f"{URL}/files/{name}").status_code == 200


def test_hear_a_voice(browser: Browser, monkeypatch: pytest.MonkeyPatch) -> None:
    spoken: list[tuple[str, str, str]] = []

    def speak(
        texts: list[str], voice: str, rate: str, work: Path, cache: object
    ) -> tuple[Path, None, None]:
        if voice == "xx-Nobody":
            raise VoiceoverError("no such voice")
        spoken.append((texts[0], voice, rate))
        (work / "voice.wav").write_bytes(b"RIFF")
        return work / "voice.wav", None, None

    monkeypatch.setattr(projects, "synthesize", speak)
    url = "/videos/voice-sample"
    query = {"voice": "vi-VN-NamMinhNeural", "rate": "+8%"}
    answer = browser.get(url, params=query)
    assert (answer.content, answer.headers["content-type"]) == (b"RIFF", "audio/wav")
    assert spoken[0][0].startswith("Xin chào")
    assert spoken[0][1:] == ("vi-VN-NamMinhNeural", "+8%")
    assert browser.get(url, params={**query, "voice": "xx-Nobody"}).status_code == 502
    assert browser.get(url, params={**query, "voice": "a b"}).status_code == 400


def test_make_all(browser: Browser, folder: Path, rendered: list[dict[str, object]]) -> None:
    browser.submit(f"{URL}/copy")
    browser.submit("/videos", name="No script yet", description="x")
    assert "Make all (2)" in browser.get("/videos").text
    assert "Making 2 videos" in browser.submit("/videos/make-all").text
    for key in ("cold-bottle", "cold-bottle-copy"):
        assert browser.finish(f"video:{key}").error is None
    assert len(rendered) == 2
    page = browser.get("/videos").text
    assert "Make all" not in page
    assert "data-refresh" not in page
    assert "already made" in browser.submit("/videos/make-all").text


def test_a_failed_video_is_marked_in_the_list(
    browser: Browser, folder: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args: object, **kwargs: object) -> None:
        raise RuntimeError("no voice")

    monkeypatch.setattr(projects, "render", fail)
    browser.submit("/videos/make-all")
    browser.finish("video:cold-bottle")
    page = browser.get("/videos").text
    assert '<span class="tag failed">Did not work</span>' in page
    assert "Make all (1)" in page  # it can be tried again


def test_a_running_video_is_marked_in_the_list(browser: Browser, folder: Path) -> None:
    release = threading.Event()
    browser.services.jobs.start("video:cold-bottle", "x", "/", lambda job: release.wait(5))
    page = browser.get("/videos").text
    release.set()
    assert "Being made…" in page
    assert "data-refresh" in page
    assert "Make all" not in page
