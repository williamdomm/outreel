"""The ``outreel-studio`` command line, with the LLM and the renderer replaced by fakes."""

from __future__ import annotations

import importlib.metadata
import json
import shutil
import sys
from collections.abc import AsyncGenerator, Callable
from pathlib import Path
from typing import Any

import aiohttp
import edge_tts
import pytest
from edge_tts.exceptions import NoAudioReceived
from PIL import Image
from typer.testing import CliRunner

from outreel_llm import LLM, NoProviderAvailable
from outreel_studio import cli, ffmpeg, loudness, tts
from outreel_studio import render as render_module
from outreel_studio.layout import Aspect, LogoCorner
from outreel_studio.logo import Logo
from outreel_studio.models import Product, Scene, Script
from outreel_studio.platforms import PRESETS, Platform
from outreel_studio.scriptgen import generate_script, generate_variants
from outreel_studio.tts import SceneAudio, Word
from outreel_studio.voicecache import VoiceCache

DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo"

IMAGES = ["a.jpg", "b.jpg", "c.jpg", "d.jpg"]

runner = CliRunner()


@pytest.fixture(autouse=True)
def no_log_setup(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Keeps the CLI from replacing pytest's log handlers; records the requested levels."""
    levels: list[str] = []
    monkeypatch.setattr(cli, "configure_logging", lambda level, log_format: levels.append(level))
    return levels


@pytest.fixture
def brief(tmp_path: Path) -> Path:
    """A product folder with a brief and its four images."""
    folder = tmp_path / "product"
    folder.mkdir()
    for name in IMAGES:
        _write_image(folder / name)
    return _write_brief(folder / "product.json", IMAGES)


def _write_image(path: Path, size: tuple[int, int] = (400, 400)) -> None:
    Image.new("RGB", size, (30, 120, 200)).save(path, format="JPEG")


def _write_brief(path: Path, images: list[str]) -> Path:
    path.write_text(
        json.dumps({"name": "Bottle", "description": "Cold.", "images": images}), encoding="utf-8"
    )
    return path


@pytest.fixture
def renders(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """Replaces the renderer; each call's arguments are recorded."""
    calls: list[dict[str, Any]] = []

    def fake_render(
        script: Script,
        images: list[Path],
        out: Path,
        music: Path | None,
        keep_work: bool,
        aspect: Aspect,
        use_cache: bool,
        logo: Logo | None,
        label: str,
    ) -> Path:
        script.check_images(len(images))
        calls.append(
            {
                "script": script,
                "images": images,
                "out": out,
                "music": music,
                "keep": keep_work,
                "aspect": aspect,
                "cache": use_cache,
                "logo": logo,
                "label": label,
            }
        )
        return out

    monkeypatch.setattr(cli, "render", fake_render)
    return calls


@pytest.fixture
def fake_llm(monkeypatch: pytest.MonkeyPatch, make_llm: Callable[..., LLM]) -> None:
    """Serves ``generate_script`` with a fake model instead of the configured providers."""
    llm = make_llm(1)
    monkeypatch.setattr(cli, "generate_script", lambda product: generate_script(product, llm))


def _script_file(folder: Path) -> Path:
    path = folder / "script.json"
    Script.load(DEMO / "script.json").model_copy(update={"hashtags": ["#a", "b c"]}).save(path)
    return path


def test_help_lists_commands() -> None:
    result = runner.invoke(cli.app, ["--help"])
    assert result.exit_code == 0
    for word in ("script", "render", "batch", "make", "voices", "--log-level"):
        assert word in result.output


def test_render_help_lists_options() -> None:
    result = runner.invoke(cli.app, ["render", "--help"])
    assert result.exit_code == 0
    for word in (
        "--out",
        "-o",
        "--music",
        "--keep-work",
        "--voice",
        "--rate",
        "--dry-run",
        "--aspect",
        "--no-cache",
    ):
        assert word in result.output


def test_log_level(brief: Path, no_log_setup: list[str], fake_llm: None) -> None:
    result = runner.invoke(cli.app, ["-v", "DEBUG", "script", str(brief)])
    assert result.exit_code == 0, result.output
    assert no_log_setup == ["DEBUG"]


def test_log_level_from_environment(
    monkeypatch: pytest.MonkeyPatch, brief: Path, no_log_setup: list[str], fake_llm: None
) -> None:
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "WARNING")
    assert runner.invoke(cli.app, ["script", str(brief)]).exit_code == 0
    assert no_log_setup == ["WARNING"]


def test_script_writes_next_to_brief(brief: Path, fake_llm: None) -> None:
    result = runner.invoke(cli.app, ["script", str(brief)])
    assert result.exit_code == 0, result.output
    out = brief.with_name("script.json")
    assert result.stdout == f"Script: {out}\n"
    script = Script.load(out)
    assert script.title == "Bottle"
    assert script.scenes[0].image == 1


def test_script_out_option(brief: Path, tmp_path: Path, fake_llm: None) -> None:
    out = tmp_path / "elsewhere.json"
    result = runner.invoke(cli.app, ["script", str(brief), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert out.exists()
    assert not brief.with_name("script.json").exists()


def test_script_without_keys(monkeypatch: pytest.MonkeyPatch, brief: Path) -> None:
    def no_provider(product: Product) -> Script:
        raise NoProviderAvailable("No API key set for any model routed to 'video_script'.")

    monkeypatch.setattr(cli, "generate_script", no_provider)
    result = runner.invoke(cli.app, ["script", str(brief)])
    assert result.exit_code == 1
    assert "No API key set for any model routed to 'video_script'." in result.stderr
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert not brief.with_name("script.json").exists()


def test_script_with_real_config_and_no_keys(brief: Path, tmp_path: Path) -> None:
    """The real gateway, with no keys in the environment, stops before any network call."""
    repo = Path(__file__).resolve().parents[3]
    result = runner.invoke(
        cli.app,
        ["script", str(brief)],
        env={"OUTREEL_LLM_CONFIG": str(repo / "config" / "llm.toml")},
    )
    assert result.exit_code == 1
    assert "OPENROUTER_API_KEY" in result.stderr
    assert "Traceback" not in result.output


def test_script_with_missing_config(brief: Path, tmp_path: Path) -> None:
    """A missing config file is one message on stderr, not a traceback."""
    path = tmp_path / "absent.toml"
    result = runner.invoke(cli.app, ["script", str(brief)], env={"OUTREEL_LLM_CONFIG": str(path)})
    assert result.exit_code == 1
    assert result.stderr == f"Config file {path} does not exist.\n"
    assert isinstance(result.exception, SystemExit)
    assert not brief.with_name("script.json").exists()


def _variants(count: int) -> dict[str, Any]:
    scenes = [[{"text": f"Hook {n}.", "image": n % len(IMAGES)}] for n in range(1, count + 1)]
    return {
        "scripts": [
            {"title": f"V{n}", "scenes": s, "caption": "", "hashtags": []}
            for n, s in enumerate(scenes, start=1)
        ]
    }


@pytest.fixture
def fake_variants(monkeypatch: pytest.MonkeyPatch, make_llm: Callable[..., LLM]) -> list[int]:
    """Serves ``generate_variants`` with a fake model; records each requested count."""
    counts: list[int] = []

    def fake(product: Product, count: int) -> list[Script]:
        counts.append(count)
        return generate_variants(product, count, make_llm(outputs=[_variants(count)]))

    monkeypatch.setattr(cli, "generate_variants", fake)
    return counts


def test_script_variants_next_to_brief(brief: Path, fake_variants: list[int]) -> None:
    result = runner.invoke(cli.app, ["script", str(brief), "--variants", "3"])
    assert result.exit_code == 0, result.output
    paths = [brief.with_name(f"script.v{n}.json") for n in (1, 2, 3)]
    assert result.stdout == "".join(f"Script: {p}\n" for p in paths)
    assert [Script.load(p).scenes[0].text for p in paths] == ["Hook 1.", "Hook 2.", "Hook 3."]
    assert fake_variants == [3]
    assert not brief.with_name("script.json").exists()


def test_script_variants_out_folder(brief: Path, tmp_path: Path, fake_variants: list[int]) -> None:
    folder = tmp_path / "variants" / "bottle"
    result = runner.invoke(cli.app, ["script", str(brief), "--variants", "2", "-o", str(folder)])
    assert result.exit_code == 0, result.output
    assert sorted(p.name for p in folder.iterdir()) == ["script.v1.json", "script.v2.json"]
    assert not brief.with_name("script.v1.json").exists()


def test_script_one_variant_is_script_json(
    brief: Path, fake_llm: None, fake_variants: list[int]
) -> None:
    result = runner.invoke(cli.app, ["script", str(brief), "--variants", "1"])
    assert result.exit_code == 0, result.output
    assert brief.with_name("script.json").exists()
    assert fake_variants == []


@pytest.mark.parametrize("count", ["0", "6"])
def test_script_variants_out_of_range(brief: Path, fake_variants: list[int], count: str) -> None:
    result = runner.invoke(cli.app, ["script", str(brief), "--variants", count])
    assert result.exit_code == 2
    assert "--variants" in result.stderr
    assert fake_variants == []


def test_script_variants_llm_error(monkeypatch: pytest.MonkeyPatch, brief: Path) -> None:
    def no_provider(product: Product, count: int) -> list[Script]:
        raise NoProviderAvailable("No API key set for any model routed to 'video_script'.")

    monkeypatch.setattr(cli, "generate_variants", no_provider)
    result = runner.invoke(cli.app, ["script", str(brief), "--variants", "2"])
    assert result.exit_code == 1
    assert "No API key set" in result.stderr
    assert not brief.with_name("script.v1.json").exists()


def test_make_with_invalid_config(brief: Path, tmp_path: Path) -> None:
    """A TOML syntax error names the file and the line, on one line, before any render."""
    path = tmp_path / "llm.toml"
    path.write_text("[routes]\ndefault = \n", encoding="utf-8")
    result = runner.invoke(cli.app, ["make", str(brief)], env={"OUTREEL_LLM_CONFIG": str(path)})
    assert result.exit_code == 1
    assert result.stderr.startswith(f"Invalid config file {path}: TOML syntax error: ")
    assert "line 2" in result.stderr
    assert result.stderr.count("\n") == 1
    assert not brief.with_name("video.mp4").exists()


def test_render(
    brief: Path, renders: list[dict[str, Any]], write_tone: Callable[[Path], Path]
) -> None:
    script = _script_file(brief.parent)
    music = write_tone(brief.parent / "track.mp3")
    result = runner.invoke(
        cli.app,
        ["render", str(brief), str(script), "--music", str(music), "--keep-work"],
    )
    assert result.exit_code == 0, result.output
    video = brief.with_name("video.mp4")
    post = brief.with_name("video.txt")
    (call,) = renders
    assert call["images"] == [(brief.parent / n).resolve() for n in IMAGES]
    assert call["out"] == video
    assert call["music"] == music
    assert call["keep"] is True
    assert call["script"] == Script.load(script)
    assert result.stdout == (
        f"Video: {video}\nSubtitles: {brief.with_name('video.srt')}\n"
        f"Cover: {brief.with_name('video.cover.jpg')}\nCaption: {post}\n"
    )
    caption = Script.load(DEMO / "script.json").caption
    assert post.read_text(encoding="utf-8") == f"{caption}\n\n#a #bc\n"


def test_render_music_folder(
    brief: Path,
    tmp_path: Path,
    renders: list[dict[str, Any]],
    caplog: pytest.LogCaptureFixture,
    write_tone: Callable[[Path], Path],
) -> None:
    script = _script_file(brief.parent)
    folder = tmp_path / "music"
    folder.mkdir()
    tracks = [write_tone(folder / name) for name in ("a.wav", "b.wav", "c.wav")]
    caplog.set_level("INFO", logger="outreel_studio.music")
    for _ in range(2):
        args = ["render", str(brief), str(script), "--music", str(folder)]
        result = runner.invoke(cli.app, args)
        assert result.exit_code == 0, result.output
    first, second = (call["music"] for call in renders)
    assert first == second
    assert first in tracks
    assert f"Music for Bottle: {first} (1 of 3 tracks)" in caplog.text


@pytest.mark.parametrize("command", ["render", "dry-run", "make"])
def test_unreadable_music_stops_before_any_work(
    monkeypatch: pytest.MonkeyPatch, brief: Path, renders: list[dict[str, Any]], command: str
) -> None:
    def unreachable(product: Product) -> Script:
        raise AssertionError("the LLM must not be called")

    monkeypatch.setattr(cli, "generate_script", unreachable)
    script = _script_file(brief.parent)
    music = brief.parent / "track.mp3"
    music.write_bytes(b"not music")
    args = {
        "render": ["render", str(brief), str(script)],
        "dry-run": ["render", str(brief), str(script), "--dry-run"],
        "make": ["make", str(brief)],
    }[command]
    result = runner.invoke(cli.app, [*args, "--music", str(music)])
    assert result.exit_code == 1
    assert result.stderr == f"Music {music} has no audio ffmpeg can read.\n"
    assert not renders


def test_render_out_option(brief: Path, tmp_path: Path, renders: list[dict[str, Any]]) -> None:
    script = _script_file(brief.parent)
    out = tmp_path / "clip.mp4"
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert renders[0]["out"] == out
    assert renders[0]["music"] is None
    assert renders[0]["keep"] is False
    assert renders[0]["aspect"] is Aspect.PORTRAIT
    assert (tmp_path / "clip.txt").exists()


def test_render_out_without_suffix(
    brief: Path, tmp_path: Path, renders: list[dict[str, Any]]
) -> None:
    script = _script_file(brief.parent)
    out = tmp_path / "promo"
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "-o", str(out)])
    assert result.exit_code == 0, result.output
    assert renders[0]["out"] == out


@pytest.mark.parametrize("command", ["render", "make"])
def test_out_must_be_mp4(
    brief: Path, tmp_path: Path, renders: list[dict[str, Any]], command: str
) -> None:
    """A .webm name is refused before the LLM or the renderer runs."""
    script = _script_file(brief.parent)
    args = [command, str(brief)] + ([str(script)] if command == "render" else [])
    result = runner.invoke(cli.app, [*args, "-o", str(tmp_path / "clip.webm")])
    assert result.exit_code == 1
    assert "always MP4" in result.output
    assert len(result.output.strip().splitlines()) == 1
    assert not renders


def test_missing_images(brief: Path, renders: list[dict[str, Any]]) -> None:
    script = _script_file(brief.parent)
    (brief.parent / "b.jpg").unlink()
    result = runner.invoke(cli.app, ["render", str(brief), str(script)])
    assert result.exit_code == 1
    assert "Product images cannot be used:" in result.stderr
    assert f"{(brief.parent / 'b.jpg').resolve()}: file does not exist" in result.stderr
    assert isinstance(result.exception, SystemExit)
    assert not renders


def test_unreadable_images_reported_together(brief: Path, renders: list[dict[str, Any]]) -> None:
    script = _script_file(brief.parent)
    (brief.parent / "a.jpg").write_bytes(b"not an image")
    (brief.parent / "c.jpg").unlink()
    result = runner.invoke(cli.app, ["render", str(brief), str(script)])
    assert result.exit_code == 1
    assert f"{(brief.parent / 'a.jpg').resolve()}: not an image Pillow can read" in (result.stderr)
    assert f"{(brief.parent / 'c.jpg').resolve()}: file does not exist" in result.stderr
    assert "Traceback" not in result.output
    assert not renders


def test_script_checks_images_before_the_llm(monkeypatch: pytest.MonkeyPatch, brief: Path) -> None:
    def unreachable(product: Product) -> Script:
        raise AssertionError("the LLM must not be called")

    monkeypatch.setattr(cli, "generate_script", unreachable)
    (brief.parent / "d.jpg").write_bytes(b"")
    result = runner.invoke(cli.app, ["make", str(brief)])
    assert result.exit_code == 1
    assert "d.jpg: not an image Pillow can read" in result.stderr
    assert not brief.with_name("script.json").exists()


def test_small_image_warns_and_renders(
    brief: Path, renders: list[dict[str, Any]], caplog: pytest.LogCaptureFixture
) -> None:
    script = _script_file(brief.parent)
    _write_image(brief.parent / "b.jpg", (640, 300))
    result = runner.invoke(cli.app, ["render", str(brief), str(script)])
    assert result.exit_code == 0, result.output
    assert len(renders) == 1
    (record,) = [r for r in caplog.records if r.levelname == "WARNING"]
    assert "b.jpg is only 640x300 px" in record.getMessage()


def test_invalid_brief(brief: Path) -> None:
    brief.write_text('{"name": "x"}', encoding="utf-8")
    result = runner.invoke(cli.app, ["script", str(brief)])
    assert result.exit_code == 1
    assert f"Invalid product brief {brief}" in result.stderr


def _cp1252(path: Path) -> None:
    """Rewrites a JSON file in Windows-1252 with a non-ASCII name, so it is not UTF-8."""
    data = json.loads(path.read_text(encoding="utf-8"))
    key = "name" if "name" in data else "title"
    data[key] = "Café"
    path.write_bytes(json.dumps(data, ensure_ascii=False).encode("cp1252"))


@pytest.mark.parametrize("command", ["script", "render"])
def test_brief_that_is_not_utf8(brief: Path, no_rendering: None, command: str) -> None:
    script = _script_file(brief.parent)
    _cp1252(brief)
    args = [command, str(brief)] + ([str(script), "--dry-run"] if command == "render" else [])
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 1
    assert result.stderr.strip() == f"{brief} is not UTF-8 text"
    assert "Traceback" not in result.output
    assert not isinstance(result.exception, UnicodeDecodeError)


def test_script_that_is_not_utf8(brief: Path, no_rendering: None) -> None:
    script = _script_file(brief.parent)
    _cp1252(script)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--dry-run"])
    assert result.exit_code == 1
    assert result.stderr.strip() == f"{script} is not UTF-8 text"


def test_render_accepts_files_with_a_byte_order_mark(brief: Path, no_rendering: None) -> None:
    script = _script_file(brief.parent)
    for path in (brief, script):
        path.write_bytes(b"\xef\xbb\xbf" + path.read_bytes())
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Estimated total: " in result.stdout


def test_invalid_script(brief: Path, renders: list[dict[str, Any]]) -> None:
    script = brief.with_name("script.json")
    script.write_text('{"title": "x", "scenes": [], "extra": 1}', encoding="utf-8")
    result = runner.invoke(cli.app, ["render", str(brief), str(script)])
    assert result.exit_code == 1
    assert f"Invalid script {script}" in result.stderr
    assert not renders


def test_render_rejects_script_that_does_not_fit(
    brief: Path, renders: list[dict[str, Any]]
) -> None:
    script = _script_file(brief.parent)  # the demo script uses images 0 to 3
    _write_brief(brief, IMAGES[:2])
    result = runner.invoke(cli.app, ["render", str(brief), str(script)])
    assert result.exit_code == 1
    assert "Scene 1 uses image 2, but only 2 images exist." in result.stderr


def test_make(brief: Path, renders: list[dict[str, Any]], fake_llm: None) -> None:
    result = runner.invoke(cli.app, ["make", str(brief)])
    assert result.exit_code == 0, result.output
    script = brief.with_name("script.json")
    video = brief.with_name("video.mp4")
    assert result.stdout == (
        f"Script: {script}\nVideo: {video}\nSubtitles: {brief.with_name('video.srt')}\n"
        f"Cover: {brief.with_name('video.cover.jpg')}\nCaption: {brief.with_name('video.txt')}\n"
    )
    assert renders[0]["script"] == Script.load(script)
    assert brief.with_name("video.txt").read_text(encoding="utf-8") == (
        "Meet the bottle.\n\n#bottle #colddrinks\n"
    )


def test_demo_brief_resolves_images(tmp_path: Path, renders: list[dict[str, Any]]) -> None:
    folder = tmp_path / "demo"
    shutil.copytree(DEMO, folder, ignore=shutil.ignore_patterns("video*"))
    for name in Product.load(folder / "product.json").images:
        _write_image(folder / name)
    result = runner.invoke(
        cli.app, ["render", str(folder / "product.json"), str(folder / "script.json")]
    )
    assert result.exit_code == 0, result.output
    assert len(renders[0]["images"]) == 4


def test_render_voice_and_rate_override(brief: Path, renders: list[dict[str, Any]]) -> None:
    script = _script_file(brief.parent)
    before = script.read_text(encoding="utf-8")
    result = runner.invoke(
        cli.app,
        ["render", str(brief), str(script), "--voice", "en-GB-SoniaNeural", "--rate", "-5%"],
    )
    assert result.exit_code == 0, result.output
    used = renders[0]["script"]
    assert (used.voice, used.rate) == ("en-GB-SoniaNeural", "-5%")
    assert used.scenes == Script.load(script).scenes
    assert script.read_text(encoding="utf-8") == before  # the file is not changed


def test_render_rate_only_keeps_script_voice(brief: Path, renders: list[dict[str, Any]]) -> None:
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--rate", "+12%"])
    assert result.exit_code == 0, result.output
    used = renders[0]["script"]
    assert used.voice == Script.load(script).voice
    assert used.rate == "+12%"


def test_render_without_overrides_uses_script(brief: Path, renders: list[dict[str, Any]]) -> None:
    script = _script_file(brief.parent)
    assert runner.invoke(cli.app, ["render", str(brief), str(script)]).exit_code == 0
    assert renders[0]["script"] == Script.load(script)


@pytest.mark.parametrize("rate", ["8%", "+8", "fast", "+8.5%", "+ 8%", ""])
def test_invalid_rate_is_a_usage_error(
    brief: Path, renders: list[dict[str, Any]], rate: str
) -> None:
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--rate", rate])
    assert result.exit_code == 2
    assert "--rate" in result.stderr
    assert "signed percentage" in result.stderr
    assert not renders


def test_empty_voice_is_a_usage_error(brief: Path, renders: list[dict[str, Any]]) -> None:
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--voice", "  "])
    assert result.exit_code == 2
    assert "--voice" in result.stderr
    assert not renders


def test_make_invalid_rate_stops_before_the_llm(
    monkeypatch: pytest.MonkeyPatch, brief: Path
) -> None:
    def unreachable(product: Product) -> Script:
        raise AssertionError("the LLM must not be called")

    monkeypatch.setattr(cli, "generate_script", unreachable)
    result = runner.invoke(cli.app, ["make", str(brief), "--rate", "10%"])
    assert result.exit_code == 2
    assert not brief.with_name("script.json").exists()


def test_make_voice_and_rate_override(
    brief: Path, renders: list[dict[str, Any]], fake_llm: None
) -> None:
    result = runner.invoke(
        cli.app, ["make", str(brief), "--voice", "en-US-AndrewMultilingualNeural", "--rate", "+0%"]
    )
    assert result.exit_code == 0, result.output
    used = renders[0]["script"]
    assert (used.voice, used.rate) == ("en-US-AndrewMultilingualNeural", "+0%")
    saved = Script.load(brief.with_name("script.json"))
    assert (saved.voice, saved.rate) == (Script.model_fields["voice"].default, "+8%")


class _StopAfterTTSError(Exception):
    """Ends a real render right after the voiceover call."""


def test_override_reaches_edge_tts(monkeypatch: pytest.MonkeyPatch, brief: Path) -> None:
    """With the real renderer, the overridden voice and rate are what TTS receives."""
    calls: list[tuple[list[str], str, str]] = []

    def fake_synthesize(
        texts: list[str], voice: str, rate: str, workdir: Path, cache: VoiceCache | None
    ) -> None:
        calls.append((texts, voice, rate))
        raise _StopAfterTTSError

    monkeypatch.setattr(tts, "synthesize", fake_synthesize)
    monkeypatch.setattr(render_module, "check_font", lambda fonts_dir, family: None)
    script = _script_file(brief.parent)
    result = runner.invoke(
        cli.app,
        ["render", str(brief), str(script), "--voice", "vi-VN-HoaiMyNeural", "--rate", "-10%"],
    )
    assert isinstance(result.exception, _StopAfterTTSError)
    ((texts, voice, rate),) = calls
    assert texts == [s.text for s in Script.load(script).scenes]
    assert (voice, rate) == ("vi-VN-HoaiMyNeural", "-10%")


@pytest.fixture
def no_rendering(monkeypatch: pytest.MonkeyPatch) -> None:
    """Makes any voiceover, ffmpeg call or render fail the test."""

    def unreachable(*args: object, **kwargs: object) -> None:
        raise AssertionError("a dry run must not render")

    monkeypatch.setattr(cli, "render", unreachable)
    monkeypatch.setattr(tts, "synthesize", unreachable)
    monkeypatch.setattr(ffmpeg, "run", unreachable)


def test_render_dry_run_prints_plan(brief: Path, no_rendering: None) -> None:
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--dry-run"])
    assert result.exit_code == 0, result.output
    out = result.stdout
    for header in ("Scene", "Image", "Headline", "Words", "Est. s"):
        assert header in out
    assert "c.jpg" in out  # scene 1 uses image 2
    assert "Ice at 5 PM?" in out
    # 14 words at 2.6 words/s * 1.08, plus the 0.25 s gap
    assert "5.2" in out
    assert out.rstrip().splitlines()[-1].startswith("Estimated total: ")
    assert "(6 scenes, en-US-AvaMultilingualNeural at +8%)" in out
    assert not brief.with_name("video.mp4").exists()
    assert not brief.with_name("video.txt").exists()
    assert not brief.with_name("video_work").exists()


def test_render_dry_run_shows_markup_literally(
    brief: Path, no_rendering: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("COLUMNS", "250")
    script = Script.load(DEMO / "script.json")
    scenes = list(script.scenes)
    scenes[0] = scenes[0].model_copy(update={"headline": "Cold [/b] all day"})
    path = brief.parent / "script.json"
    script.model_copy(update={"scenes": scenes}).save(path)
    result = runner.invoke(cli.app, ["render", str(brief), str(path), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "Cold [/b] all day" in result.stdout


def test_render_dry_run_uses_rate_override(brief: Path, no_rendering: None) -> None:
    script = _script_file(brief.parent)
    totals = []
    for rate in ("+0%", "+50%"):
        result = runner.invoke(
            cli.app, ["render", str(brief), str(script), "--dry-run", "--rate", rate]
        )
        assert result.exit_code == 0, result.output
        last = result.stdout.rstrip().splitlines()[-1]
        assert f"at {rate})" in last
        totals.append(float(last.split()[2]))
    assert totals[1] < totals[0]


def test_render_dry_run_checks_images(brief: Path, no_rendering: None) -> None:
    script = _script_file(brief.parent)
    (brief.parent / "b.jpg").unlink()
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--dry-run"])
    assert result.exit_code == 1
    assert "Product images cannot be used:" in result.stderr


def test_render_dry_run_checks_script_fits(brief: Path, no_rendering: None) -> None:
    script = _script_file(brief.parent)
    _write_brief(brief, IMAGES[:2])
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--dry-run"])
    assert result.exit_code == 1
    assert "Scene 1 uses image 2, but only 2 images exist." in result.stderr
    assert "Estimated total" not in result.stdout


def test_render_dry_run_rejects_bad_script_rate(brief: Path, no_rendering: None) -> None:
    script = brief.with_name("script.json")
    Script.load(DEMO / "script.json").model_copy(update={"rate": "fast"}).save(script)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--dry-run"])
    assert result.exit_code == 1
    assert "Rate 'fast' is not a signed percentage" in result.stderr


@pytest.mark.parametrize(
    ("value", "aspect"),
    [("9:16", Aspect.PORTRAIT), ("1:1", Aspect.SQUARE), ("16:9", Aspect.LANDSCAPE)],
)
def test_render_aspect(
    brief: Path, renders: list[dict[str, Any]], value: str, aspect: Aspect
) -> None:
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--aspect", value])
    assert result.exit_code == 0, result.output
    assert renders[0]["aspect"] is aspect


def test_make_aspect(brief: Path, renders: list[dict[str, Any]], fake_llm: None) -> None:
    result = runner.invoke(cli.app, ["make", str(brief), "--aspect", "16:9"])
    assert result.exit_code == 0, result.output
    assert renders[0]["aspect"] is Aspect.LANDSCAPE


@pytest.mark.parametrize(("args", "cache"), [([], True), (["--no-cache"], False)])
def test_render_cache_option(
    brief: Path, renders: list[dict[str, Any]], args: list[str], cache: bool
) -> None:
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), *args])
    assert result.exit_code == 0, result.output
    assert renders[0]["cache"] is cache


@pytest.mark.parametrize(("args", "cache"), [([], True), (["--no-cache"], False)])
def test_make_cache_option(
    brief: Path, renders: list[dict[str, Any]], fake_llm: None, args: list[str], cache: bool
) -> None:
    result = runner.invoke(cli.app, ["make", str(brief), *args])
    assert result.exit_code == 0, result.output
    assert renders[0]["cache"] is cache


@pytest.mark.parametrize("value", ["4:5", "square", ""])
def test_unknown_aspect_is_a_usage_error(
    brief: Path, renders: list[dict[str, Any]], value: str
) -> None:
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--aspect", value])
    assert result.exit_code == 2
    assert not renders


@pytest.mark.parametrize(
    ("value", "line"),
    [
        (None, "Output: 9:16, 1080x1920"),
        ("1:1", "Output: 1:1, 1080x1080"),
        ("16:9", "Output: 16:9, 1920x1080"),
    ],
)
def test_render_dry_run_shows_output_size(
    brief: Path, no_rendering: None, value: str | None, line: str
) -> None:
    script = _script_file(brief.parent)
    args = ["render", str(brief), str(script), "--dry-run"]
    if value is not None:
        args += ["--aspect", value]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    lines = result.stdout.rstrip().splitlines()
    assert lines[-2] == line
    assert lines[-1].startswith("Estimated total: ")


def test_aspect_reaches_frames_clips_and_subtitles(
    monkeypatch: pytest.MonkeyPatch, brief: Path, tmp_path: Path
) -> None:
    """With the real renderer and faked TTS and ffmpeg, every step gets the 1:1 geometry."""

    def fake_synthesize(
        texts: list[str], voice: str, rate: str, workdir: Path, cache: VoiceCache | None
    ) -> tuple[Path, list[SceneAudio], list[Word]]:
        scenes = [SceneAudio(start=float(i), duration=1.0) for i in range(len(texts))]
        return workdir / "voice.wav", scenes, [Word("hi", 0.0, 0.5)]

    ffmpeg_calls: list[list[str]] = []

    def fake_run(args: list[str], cwd: Path | None = None) -> None:
        ffmpeg_calls.append(args)
        if "+faststart" in args or args[-1].endswith("cover.jpg"):  # render renames these
            Path(args[-1]).write_bytes(b"")

    monkeypatch.setattr(tts, "synthesize", fake_synthesize)
    monkeypatch.setattr(ffmpeg, "run", fake_run)
    monkeypatch.setattr(loudness, "leveling_filter", lambda path: "anull")
    monkeypatch.setattr(render_module, "check_font", lambda fonts_dir, family: None)
    script = _script_file(brief.parent)
    out = tmp_path / "square.mp4"
    result = runner.invoke(
        cli.app,
        ["render", str(brief), str(script), "-o", str(out), "--aspect", "1:1", "--keep-work"],
    )
    assert result.exit_code == 0, result.output
    work = tmp_path / "square_work"
    frames = sorted(work.glob("frame_*.jpg"))
    assert frames
    for frame in frames:
        with Image.open(frame) as img:
            assert img.size == (1080, 1080)
    clip_filters = [
        a[a.index("-vf") + 1] for a in ffmpeg_calls if Path(a[-1]).name.startswith("clip_")
    ]
    assert clip_filters
    assert all(":s=1080x1080:" in vf for vf in clip_filters)
    subs = (work / "subs.ass").read_text(encoding="utf-8")
    assert "PlayResX: 1080\nPlayResY: 1080\n" in subs
    assert "PlayResX: 1080\nPlayResY: 1080\n" in (work / "cover.ass").read_text(encoding="utf-8")


def test_unknown_log_level_in_environment(
    monkeypatch: pytest.MonkeyPatch, brief: Path, no_log_setup: list[str]
) -> None:
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "loud")
    result = runner.invoke(cli.app, ["script", str(brief)])
    assert result.exit_code == 1
    assert result.stderr.startswith("OUTREEL_LOG_LEVEL must be one of DEBUG, INFO, WARNING")
    assert "Traceback" not in result.output
    assert no_log_setup == []
    assert not brief.with_name("script.json").exists()


def test_unknown_log_level_option(brief: Path, no_log_setup: list[str]) -> None:
    result = runner.invoke(cli.app, ["-v", "loud", "script", str(brief)])
    assert result.exit_code == 2
    assert "loud" in result.output
    assert no_log_setup == []


def test_log_level_option_ignores_case(
    brief: Path, no_log_setup: list[str], fake_llm: None
) -> None:
    result = runner.invoke(cli.app, ["-v", "debug", "script", str(brief)])
    assert result.exit_code == 0, result.output
    assert no_log_setup == ["DEBUG"]


def test_render_reports_a_voiceover_failure(monkeypatch: pytest.MonkeyPatch, brief: Path) -> None:
    async def no_audio(self: edge_tts.Communicate) -> AsyncGenerator[dict[str, Any], None]:
        raise NoAudioReceived("No audio was received.")
        yield {}  # pragma: no cover - makes this an async generator

    monkeypatch.setattr(edge_tts.Communicate, "stream", no_audio)
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script)])
    assert result.exit_code == 1
    # Earlier tests may leave a log handler on stderr, so only the last line is the CLI's.
    assert (
        result.stderr.splitlines()[-1]
        == "Render failed: Voiceover for scene 1 failed: No audio was received."
    )
    assert "Traceback" not in result.output
    assert isinstance(result.exception, SystemExit)
    assert not brief.with_name("video.mp4").exists()


def test_speak_scene_wraps_connection_errors(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    async def offline(text: str, voice: str, rate: str, mp3: Path) -> list[Any]:
        raise aiohttp.ClientConnectionError("Cannot connect to host")

    monkeypatch.setattr(tts, "_speak", offline)
    with pytest.raises(tts.VoiceoverError, match=r"^Voiceover for scene 3 failed: Cannot connect"):
        tts._speak_scene(2, "Hi", "en-US-AriaNeural", "+0%", tmp_path / "v.mp3")


def test_render_reports_an_ffmpeg_failure(monkeypatch: pytest.MonkeyPatch, brief: Path) -> None:
    async def silent(text: str, voice: str, rate: str, mp3: Path) -> list[Any]:
        mp3.write_bytes(b"")
        return []

    def fail(args: list[str], cwd: Path | None = None) -> None:
        raise RuntimeError("ffmpeg failed (1):\nInvalid data found when processing input")

    monkeypatch.setattr(tts, "_speak", silent)
    monkeypatch.setattr(ffmpeg, "run", fail)
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script)])
    assert result.exit_code == 1
    assert (
        result.stderr.splitlines()[-1]
        == "Render failed: ffmpeg failed (1): Invalid data found when processing input"
    )
    assert "Traceback" not in result.output


def test_make_reports_a_render_failure(
    monkeypatch: pytest.MonkeyPatch, brief: Path, fake_llm: None
) -> None:
    def fail(*args: Any, **kwargs: Any) -> Path:
        raise RuntimeError("ffmpeg failed (1):\nboom")

    monkeypatch.setattr(cli, "render", fail)
    result = runner.invoke(cli.app, ["make", str(brief)])
    assert result.exit_code == 1
    assert result.stderr.splitlines()[-1] == "Render failed: ffmpeg failed (1): boom"
    assert "Traceback" not in result.output
    assert not brief.with_name("video.txt").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="runs a script through its shebang line")
def test_ffmpeg_error_output_that_is_not_utf8(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stub = tmp_path / "ffmpeg"
    stub.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "sys.stderr.buffer.write(b'bad name \\xff\\xfe here\\n')\n"
        "sys.exit(1)\n",
        encoding="utf-8",
    )
    stub.chmod(0o755)
    monkeypatch.setattr(ffmpeg, "FFMPEG", str(stub))
    with pytest.raises(RuntimeError, match=r"^ffmpeg failed \(1\):\nbad name \ufffd\ufffd here$"):
        ffmpeg.run(["-i", "x.mp4", "y.mp4"])


def test_version_prints_the_installed_version(monkeypatch: pytest.MonkeyPatch) -> None:
    # Eager: works even when settings are invalid, before logging is configured.
    monkeypatch.setenv("OUTREEL_LOG_LEVEL", "not-a-level")
    result = runner.invoke(cli.app, ["--version"])
    assert result.exit_code == 0
    version = importlib.metadata.version("outreel-studio")
    assert result.output.strip() == f"outreel-studio {version}"


def _brand(path: Path) -> Path:
    Image.new("RGBA", (300, 80), (0, 0, 255, 128)).save(path)
    return path


def test_render_logo_from_the_brief_and_from_options(
    brief: Path, tmp_path: Path, renders: list[dict[str, Any]]
) -> None:
    script = _script_file(brief.parent)
    own = _brand(brief.parent / "own.png")
    data = json.loads(brief.read_text(encoding="utf-8"))
    data |= {"logo": "own.png", "logo_corner": "bottom-right", "logo_opacity": 0.5}
    brief.write_text(json.dumps(data), encoding="utf-8")
    other = _brand(tmp_path / "other.png")

    base = ["render", str(brief), str(script)]
    assert runner.invoke(cli.app, base).exit_code == 0
    args = [*base, "--logo", str(other), "--logo-corner", "top-left", "--logo-opacity", "1"]
    assert runner.invoke(cli.app, args).exit_code == 0
    assert [c["logo"] for c in renders] == [
        Logo(own.resolve(), LogoCorner.BOTTOM_RIGHT, 0.5),
        Logo(other.resolve(), LogoCorner.TOP_LEFT, 1.0),
    ]


def test_bad_logo_stops_make_before_the_llm(monkeypatch: pytest.MonkeyPatch, brief: Path) -> None:
    def unreachable(product: Product) -> Script:
        raise AssertionError("the LLM must not be called")

    monkeypatch.setattr(cli, "generate_script", unreachable)
    result = runner.invoke(cli.app, ["make", str(brief), "--logo", "missing.png"])
    assert result.exit_code == 1
    assert "Logo cannot be used:" in result.stderr


@pytest.mark.parametrize("args", [["--logo-opacity", "0"], ["--logo-corner", "middle"]])
def test_logo_usage_errors(brief: Path, renders: list[dict[str, Any]], args: list[str]) -> None:
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), *args])
    assert result.exit_code == 2
    assert renders == []


def _length(monkeypatch: pytest.MonkeyPatch, seconds: float) -> None:
    """Every video looks ``seconds`` long."""
    info = ffmpeg.VideoInfo((1080, 1920), seconds)
    monkeypatch.setattr(ffmpeg, "video_info", lambda path: info)


def test_platform_picks_the_aspect_and_warns_about_length(
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    brief: Path,
    renders: list[dict[str, Any]],
    fake_llm: None,
) -> None:
    script = _script_file(brief.parent)
    limit = PRESETS[Platform.FEED].max_seconds
    render = ["render", str(brief), str(script), "--platform", "feed"]

    _length(monkeypatch, limit)
    assert runner.invoke(cli.app, render).exit_code == 0
    assert "limit" not in caplog.text
    _length(monkeypatch, limit + 1)
    assert runner.invoke(cli.app, [*render, "--aspect", "16:9"]).exit_code == 0
    assert "limit set for feed" in caplog.text
    caplog.clear()
    assert runner.invoke(cli.app, ["make", str(brief), "--platform", "youtube"]).exit_code == 0

    aspects = [c["aspect"] for c in renders]
    assert aspects == [Aspect.SQUARE, Aspect.LANDSCAPE, Aspect.LANDSCAPE]


def test_platform_dry_run_warns_from_the_estimate(
    brief: Path, no_rendering: None, caplog: pytest.LogCaptureFixture
) -> None:
    script = _script_file(brief.parent)
    loaded = Script.load(script)
    scene = loaded.scenes[0].model_copy(update={"text": "word " * 400})
    loaded.model_copy(update={"scenes": [scene]}).save(script)
    args = ["render", str(brief), str(script), "--dry-run", "--platform", "shorts"]
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 0, result.output
    assert "Output: 9:16, 1080x1920" in result.stdout
    assert "limit set for shorts" in caplog.text


def test_unknown_platform_is_a_usage_error(brief: Path, renders: list[dict[str, Any]]) -> None:
    script = _script_file(brief.parent)
    result = runner.invoke(cli.app, ["render", str(brief), str(script), "--platform", "fax"])
    assert result.exit_code == 2
    assert renders == []


def test_dry_run_describes_video_clips(
    monkeypatch: pytest.MonkeyPatch,
    brief: Path,
    renders: list[dict[str, Any]],
    write_clip: Callable[..., Path],
) -> None:
    monkeypatch.setenv("COLUMNS", "200")
    write_clip(brief.parent / "use.mp4")  # 1 s
    _write_brief(brief, ["a.jpg", "use.mp4"])
    path = brief.parent / "script.json"
    scenes = [Scene(text="Cold drinks all day long", image=1), Scene(text="Go", image=0)]
    Script(title="t", scenes=scenes).save(path)
    result = runner.invoke(cli.app, ["render", str(brief), str(path), "--dry-run"])
    assert result.exit_code == 0, result.output
    assert "use.mp4 (clip, 1.0 s, looped)" in result.stdout
    assert " a.jpg " in result.stdout
    assert not renders


def test_unreadable_clip_stops_make_before_the_llm(
    monkeypatch: pytest.MonkeyPatch, brief: Path
) -> None:
    def unreachable(product: Product) -> Script:
        raise AssertionError("the LLM must not be called")

    monkeypatch.setattr(cli, "generate_script", unreachable)
    (brief.parent / "use.mov").write_bytes(b"not a video")
    _write_brief(brief, ["a.jpg", "use.mov"])
    result = runner.invoke(cli.app, ["make", str(brief)])
    assert result.exit_code == 1
    assert "use.mov: not a video ffmpeg can read" in result.stderr


@pytest.mark.parametrize("name", ["video.mp4", "VIDEO.MP4", "video.part.mp4", "video_work/a.mp4"])
def test_output_must_not_replace_client_footage(
    monkeypatch: pytest.MonkeyPatch, brief: Path, write_clip: Callable[..., Path], name: str
) -> None:
    """The real renderer is behind both commands; neither a voice nor an LLM is asked."""

    def unreachable(*_args: object, **_kw: object) -> None:
        raise AssertionError("no work may start")

    monkeypatch.setattr(cli, "generate_script", unreachable)
    monkeypatch.setattr(tts, "synthesize", unreachable)
    clip = brief.parent / name
    clip.parent.mkdir(exist_ok=True)
    write_clip(clip)
    if name == "VIDEO.MP4" and not (brief.parent / "video.mp4").exists():
        pytest.skip("file names are case-sensitive here")
    before = clip.read_bytes()
    _write_brief(brief, [*IMAGES[:3], name])
    path = _script_file(brief.parent)
    out = ["-o", str(brief.parent / "video.mp4")]
    for command in (["render", str(brief), str(path)], ["make", str(brief)]):
        for args in (command, command + out):
            result = runner.invoke(cli.app, args)
            assert result.exit_code == 1
            assert "would overwrite its own source" in result.stderr
    assert clip.read_bytes() == before


def test_no_logo_leaves_out_the_logo_of_the_brief(
    brief: Path, renders: list[dict[str, Any]], fake_llm: None
) -> None:
    """The brief's logo is not even opened, so a missing file does not matter."""
    script = _script_file(brief.parent)
    data = json.loads(brief.read_text(encoding="utf-8")) | {"logo": "missing.png"}
    brief.write_text(json.dumps(data), encoding="utf-8")
    for command in (["render", str(brief), str(script)], ["make", str(brief)]):
        assert runner.invoke(cli.app, command).exit_code == 1
        result = runner.invoke(cli.app, [*command, "--no-logo"])
        assert result.exit_code == 0, result.output
    assert [c["logo"] for c in renders] == [None, None]


@pytest.mark.parametrize("command", ["render", "make", "batch"])
def test_no_logo_with_a_logo_is_a_usage_error(
    brief: Path, renders: list[dict[str, Any]], command: str
) -> None:
    script = _script_file(brief.parent)
    logo = _brand(brief.parent / "own.png")
    args = {"render": [str(brief), str(script)], "make": [str(brief)], "batch": [str(brief.parent)]}
    result = runner.invoke(cli.app, [command, *args[command], "--logo", str(logo), "--no-logo"])
    assert result.exit_code == 2
    assert "--no-logo" in result.stderr
    assert renders == []


def test_ai_label_from_the_brief_and_from_the_option(
    brief: Path, renders: list[dict[str, Any]], fake_llm: None
) -> None:
    """It reaches the renderer and the caption file; '' turns the brief's label off."""
    script = _script_file(brief.parent)
    data = json.loads(brief.read_text(encoding="utf-8"))
    post = brief.with_name("video.txt")
    caption = Script.load(script).caption
    render = ["render", str(brief), str(script)]

    assert runner.invoke(cli.app, render).exit_code == 0
    assert post.read_text(encoding="utf-8") == f"{caption}\n\n#a #bc\n"

    brief.write_text(json.dumps(data | {"ai_label": "Made with AI"}), encoding="utf-8")
    assert runner.invoke(cli.app, render).exit_code == 0
    assert post.read_text(encoding="utf-8") == f"{caption}\n\nMade with AI\n\n#a #bc\n"
    assert runner.invoke(cli.app, [*render, "--ai-label", ""]).exit_code == 0
    assert "AI" not in post.read_text(encoding="utf-8").removeprefix(caption)
    assert runner.invoke(cli.app, ["make", str(brief), "--ai-label", "AI voice"]).exit_code == 0
    assert "\n\nAI voice\n\n" in post.read_text(encoding="utf-8")
    assert [c["label"] for c in renders] == ["", "Made with AI", "", "AI voice"]


def test_unusable_ai_label(brief: Path, renders: list[dict[str, Any]]) -> None:
    script = _script_file(brief.parent)
    args = ["render", str(brief), str(script)]
    assert runner.invoke(cli.app, [*args, "--ai-label", "x" * 41]).exit_code == 2
    data = json.loads(brief.read_text(encoding="utf-8")) | {"ai_label": "a\nb"}
    brief.write_text(json.dumps(data), encoding="utf-8")
    result = runner.invoke(cli.app, args)
    assert result.exit_code == 1
    assert "ai_label" in result.stderr
    assert renders == []
